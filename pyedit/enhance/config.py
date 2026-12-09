"""Opciones de la mejora de video (reescalado con IA y limpieza). SIN Qt y sin dependencias pesadas.

Cada función es opcional: `enabled` activa o no toda la mejora y, dentro, cada ajuste se puede dejar «apagado»
(limpieza Off, intensidad 100 %, nitidez 0, estabilizador Off, grano 0).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any, Dict, Optional, Tuple

TARGETS: Dict[str, Tuple[int, int]] = {"1080p": (1920, 1080), "2K": (2560, 1440), "4K": (3840, 2160)}
ENGINES = {"ai": "IA de Cat AI (cualquier GPU o el procesador)", "classic": "Clásico (Lanczos, sin IA, funciona sin GPU)"}
PROFILES = ["General / Real", "General rápido", "Anime / 2D Graphics", "Anime video (rápido)"]
PROFILE_HELP = {
    "General / Real": "Máxima calidad para video real, juegos y grabaciones de pantalla. Es el más lento.",
    "General rápido": "Mucho más rápido que el general. Buena calidad con menos carga de GPU.",
    "Anime / 2D Graphics": "Líneas limpias y colores planos (anime, dibujos, gráficos 2D). Máxima calidad.",
    "Anime video (rápido)": "Anime en video con mejor consistencia entre fotogramas y mucha velocidad.",
}
DENOISE_CHOICES = ("Off", "Suave", "Medio")
# Lo que se ve en la ventana (los valores guardados no cambian, así los ajustes de antes siguen valiendo)
LABELS = {"Off": "No", "Anime / 2D Graphics": "Anime / gráficos 2D"}


def label(value: str) -> str:
    return LABELS.get(value, value)


STAB_CHOICES = ("Off", "Suave", "Medio")
POWER_MODES = ("Eco", "Equilibrado", "Máximo")
POWER_PAUSE = {"Eco": 0.6, "Equilibrado": 0.15, "Máximo": 0.0}       # pausa = fracción del tiempo que tardó el fotograma
PRESET_NAMES = ("Fiel", "Balance", "Detalle", "Manual")
PRESETS: Dict[str, Dict[str, Any]] = {
    "Fiel":    {"denoise": "Suave", "intensity": 85, "sharp": 0, "stabilize": "Suave", "grain": 0},
    "Balance": {"denoise": "Suave", "intensity": 100, "sharp": 15, "stabilize": "Suave", "grain": 0},
    "Detalle": {"denoise": "Off", "intensity": 100, "sharp": 30, "stabilize": "Off", "grain": 8},
}
TEST_SECONDS = 5.0


@dataclass
class EnhanceSettings:
    enabled: bool = False
    engine: str = "ai"
    target: str = "4K"
    profile: str = PROFILES[0]
    preset: str = "Balance"
    denoise: str = "Suave"
    intensity: int = 100
    sharp: int = 15
    stabilize: str = "Suave"
    grain: int = 0
    power: str = "Equilibrado"
    temp_limit: int = 83
    test_mode: bool = False          # solo 5 segundos, para probar ajustes
    keep_awake: bool = True
    beep: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "EnhanceSettings":
        """Lee un diccionario guardado: ignora claves desconocidas y valores de tipo o rango inválidos."""
        s = cls()
        if not isinstance(data, dict):
            return s
        for f in fields(cls):
            if f.name not in data:
                continue
            value = data[f.name]
            default = getattr(s, f.name)
            if isinstance(default, bool):
                if isinstance(value, bool):
                    setattr(s, f.name, value)
            elif isinstance(default, int):
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    setattr(s, f.name, int(value))
            elif isinstance(value, str):
                setattr(s, f.name, value)
        return s.normalized()

    def normalized(self) -> "EnhanceSettings":
        """Deja todos los valores dentro de lo permitido (lo que no vale vuelve al predeterminado)."""
        d = EnhanceSettings()
        if self.engine not in ENGINES:
            self.engine = d.engine
        if self.target not in TARGETS:
            self.target = d.target
        if self.profile not in PROFILES:
            self.profile = d.profile
        if self.preset not in PRESET_NAMES:
            self.preset = "Manual"
        if self.denoise not in DENOISE_CHOICES:
            self.denoise = d.denoise
        if self.stabilize not in STAB_CHOICES:
            self.stabilize = d.stabilize
        if self.power not in POWER_MODES:
            self.power = d.power
        self.intensity = max(60, min(100, int(self.intensity)))
        self.sharp = max(0, min(100, int(self.sharp)))
        self.grain = max(0, min(100, int(self.grain)))
        self.temp_limit = max(70, min(90, int(self.temp_limit)))
        return self

    def apply_preset(self, name: str) -> "EnhanceSettings":
        """Aplica Fiel / Balance / Detalle (Manual no cambia nada)."""
        if name in PRESETS:
            for key, value in PRESETS[name].items():
                setattr(self, key, value)
            self.preset = name
        elif name == "Manual":
            self.preset = "Manual"
        return self

    def quality_dict(self) -> Dict[str, Any]:
        return {"denoise": self.denoise, "intensity": self.intensity, "sharp": self.sharp,
                "stabilize": self.stabilize, "grain": self.grain}

    def post_active(self) -> bool:
        """¿Algún ajuste de calidad de imagen cambia el resultado?"""
        return (self.intensity < 100 or self.sharp > 0 or self.stabilize != "Off" or self.grain > 0)


def compute_output_size(in_w: int, in_h: int, target: str) -> Tuple[int, int, float]:
    """Ajusta el video DENTRO del objetivo conservando la proporción (dimensiones pares). Devuelve (ancho, alto, escala)."""
    tw, th = TARGETS[target]
    scale = min(tw / in_w, th / in_h)
    return int(in_w * scale) // 2 * 2, int(in_h * scale) // 2 * 2, scale


@dataclass
class EnhancePlan:
    """Qué va a pasar con una secuencia de in_w × in_h: tamaño de salida, escala y avisos para mostrar al usuario."""
    ok: bool
    out_w: int
    out_h: int
    scale: float
    message: str


def plan_for(in_w: int, in_h: int, settings: EnhanceSettings) -> EnhancePlan:
    out_w, out_h, scale = compute_output_size(in_w, in_h, settings.target)
    if scale < 1.0:
        return EnhancePlan(False, in_w, in_h, scale,
                           f"La secuencia ({in_w}×{in_h}) ya es más grande que {settings.target}: elige una resolución mayor.")
    if scale < 1.05:
        return EnhancePlan(True, out_w, out_h, scale,
                           f"Salida {out_w}×{out_h} (casi la misma resolución): solo limpieza y mejora.")
    return EnhancePlan(True, out_w, out_h, scale, f"Salida {out_w}×{out_h} (×{scale:.2f}).")
