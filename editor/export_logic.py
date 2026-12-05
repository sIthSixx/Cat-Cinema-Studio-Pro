"""Opciones de exportación (SIN Qt): presets, nombres de archivo y tamaño final."""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Tuple

from pyedit.hardware import (CODEC_LABELS, CPU_ENCODERS, HardwareProfile, choose_encoder, decode_args,
                             video_codec_args)
from pyedit.project import Project

# "codec" no es un argumento de render: lo usa render_options para escoger el codificador (GPU o CPU).
PRESETS: Dict[str, Dict] = {
    "Alta calidad (H.264)": {"crf": 18, "preset": "slow", "codec": "h264"},
    "Estándar (H.264)": {"crf": 22, "preset": "medium", "codec": "h264"},
    "Borrador rápido (mitad de resolución)": {"crf": 28, "preset": "veryfast", "scale": 0.5, "codec": "h264"},
    "Alta calidad (H.265 / HEVC)": {"crf": 20, "preset": "slow", "codec": "hevc"},
    "Archivo pequeño (AV1)": {"crf": 24, "preset": "medium", "codec": "av1"},
}
DEFAULT_PRESET = "Estándar (H.264)"
# Contenedores de salida. El .cat es el formato propio (Matroska con la marca del programa; ver pyedit/catformat.py).
CONTAINERS: Dict[str, str] = {
    "MP4 (.mp4) — el más compatible": ".mp4",
    "CAT (.cat) — formato propio de Cat Cinema": ".cat",
}
DEFAULT_CONTAINER = "MP4 (.mp4) — el más compatible"
_OUTPUT_EXTS = (".mp4", ".cat")
ENCODER_MODES = {"auto": "Automático (GPU NVIDIA si hay, si no CPU)", "cpu": "Solo CPU"}

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def preset_options(name: str) -> Dict:
    """Argumentos básicos para render_project según el preset (si no existe, usa el estándar)."""
    opts = dict(PRESETS.get(name) or PRESETS[DEFAULT_PRESET])
    opts.pop("codec", None)
    return opts


def preset_codec(name: str) -> str:
    return (PRESETS.get(name) or PRESETS[DEFAULT_PRESET]).get("codec", "h264")


def available_presets(profile: Optional[HardwareProfile] = None, mode: str = "auto") -> List[str]:
    """Presets que se pueden ofrecer: sin perfil de hardware todavía, solo los H.264 (siempre funcionan)."""
    if profile is None:
        return [n for n in PRESETS if preset_codec(n) == "h264"]
    codecs = set(profile.available_codecs(allow_gpu=mode != "cpu"))
    return [n for n in PRESETS if preset_codec(n) in codecs]


def render_options(name: str, profile: Optional[HardwareProfile] = None, mode: str = "auto") -> Dict:
    """
    Argumentos completos para render_project: preset + codificador elegido (NVENC si funciona) + NVDEC.
    Si se usa NVENC se añade `fallback_video_args` (CPU) por si el codificador falla a mitad de camino.
    """
    opts = preset_options(name)
    codec = preset_codec(name)
    encoder = choose_encoder(codec, profile, mode)
    opts["video_args"] = video_codec_args(encoder, opts["crf"], opts["preset"])
    # NVDEC solo si NVENC ya demostró que el driver y la GPU responden (prueba hecha al detectar).
    hw = decode_args(profile, mode) if encoder.endswith("_nvenc") else []
    if hw:
        opts["hwaccel_args"] = hw
    if encoder.endswith("_nvenc"):
        opts["fallback_video_args"] = video_codec_args(CPU_ENCODERS[codec], opts["crf"], opts["preset"])
    return opts


def encoder_label(name: str, profile: Optional[HardwareProfile] = None, mode: str = "auto") -> str:
    """Texto para el resumen del diálogo: «H.264 · NVENC (GPU)» o «H.264 · CPU»."""
    codec = preset_codec(name)
    encoder = choose_encoder(codec, profile, mode)
    return f"{CODEC_LABELS[codec]} · " + ("NVENC (GPU NVIDIA)" if encoder.endswith("_nvenc") else "CPU")


def output_size(project: Project, scale: float = 1.0) -> Tuple[int, int]:
    """Resolución final, con la misma regla de redondeo a número par que usa el render."""
    return (max(2, int(project.width * scale) // 2 * 2),
            max(2, int(project.height * scale) // 2 * 2))


def unique_path(path: str) -> str:
    """Si el archivo ya existe agrega ' (2)', ' (3)'... para no sobrescribirlo."""
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{base} ({n}){ext}"):
        n += 1
    return f"{base} ({n}){ext}"


def safe_filename(name: str, fallback: str = "secuencia") -> str:
    cleaned = _INVALID.sub("_", name or "").strip().strip(".")
    return cleaned or fallback


def container_ext(label: str) -> str:
    return CONTAINERS.get(label, ".mp4")


def with_extension(path: str, ext: str) -> str:
    """Pone la extensión de salida (.mp4 / .cat) cambiando la que ya tuviera de esas dos; si no, la añade."""
    base, old = os.path.splitext(path)
    if old.lower() in _OUTPUT_EXTS:
        path = base
    return path + ext


def suggest_output(project_name: str, folder: str, ext: str = ".mp4") -> str:
    return unique_path(os.path.join(folder, safe_filename(project_name) + ext))
