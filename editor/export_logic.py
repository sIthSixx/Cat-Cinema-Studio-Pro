"""Opciones de exportación (SIN Qt): formatos, presets, tasa de bits, nombres de archivo y tamaño final."""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Tuple

from pyedit import formats
from pyedit.hardware import (CODEC_LABELS, CPU_ENCODERS, FAMILY_LABELS, HardwareProfile, choose_encoder, decode_args,
                             encoder_family, video_codec_args)
from pyedit.project import Project

# "codec" no es un argumento de render: lo usa render_options para escoger el codificador (GPU o CPU).
PRESETS: Dict[str, Dict] = {
    "Alta calidad (H.264)": {"crf": 18, "preset": "slow", "codec": "h264"},
    "Estándar (H.264)": {"crf": 22, "preset": "medium", "codec": "h264"},
    "Borrador rápido (mitad de resolución)": {"crf": 28, "preset": "veryfast", "scale": 0.5, "codec": "h264"},
    "Alta calidad (H.265 / HEVC)": {"crf": 20, "preset": "slow", "codec": "hevc"},
    "Archivo pequeño (AV1)": {"crf": 24, "preset": "medium", "codec": "av1"},
    "Web (VP9)": {"crf": 32, "preset": "medium", "codec": "vp9"},
    "ProRes 422 HQ (para seguir editando)": {"crf": 0, "preset": "medium", "codec": "prores"},
    "GIF animado (hasta 25 fps)": {"crf": 0, "preset": "medium", "codec": "gif"},
    "GIF ligero (mitad de tamaño, 15 fps)": {"crf": 0, "preset": "medium", "codec": "gif", "scale": 0.5,
                                             "gif_fps": 15},
}
DEFAULT_PRESET = "Estándar (H.264)"
# Formatos de salida: lo que acepta cada uno está en pyedit/formats.py (el motor usa la misma tabla).
CONTAINERS: Dict[str, str] = {
    "MP4 (.mp4) — el más compatible": ".mp4",
    "MOV (.mov) — QuickTime; también ProRes para seguir editando": ".mov",
    "MKV (.mkv) — Matroska": ".mkv",
    "WebM (.webm) — para la web (VP9 o AV1, sonido Opus)": ".webm",
    "GIF animado (.gif) — sin sonido": ".gif",
    "WAV (.wav) — solo audio, sin pérdida": ".wav",
    "FLAC (.flac) — solo audio, sin pérdida y más ligero": ".flac",
    "MP3 (.mp3) — solo audio": ".mp3",
    "M4A (.m4a) — solo audio (AAC)": ".m4a",
}
DEFAULT_CONTAINER = "MP4 (.mp4) — el más compatible"
AUDIO_ONLY_EXTS = formats.AUDIO_ONLY                 # el motor exporta solo la mezcla
_OUTPUT_EXTS = formats.OUTPUT_EXTS
ENHANCE_EXTS = (".mp4", ".mov", ".mkv")              # la mejora de video (pyedit.enhance.export) sale en estos


def is_audio_only(ext: str) -> bool:
    return formats.is_audio_only(ext)


def audio_codec_label(ext: str, kbps: Optional[int] = None, preset: str = "", bits: Optional[int] = None) -> str:
    """«AAC 192 kbps», «Opus 160 kbps», «PCM 16 bits», «FLAC», «Sin sonido» (lo que lleva ese formato)."""
    vargs = ["prores_ks"] if preset and preset_codec(preset) == "prores" else None
    return formats.audio_label(ext, kbps, vargs, bits)


def audio_has_bitrate(ext: str, preset: str = "") -> bool:
    vargs = ["prores_ks"] if preset and preset_codec(preset) == "prores" else None
    return formats.has_bitrate(formats.audio_codec(ext, vargs))


ENCODER_MODES = {"auto": "Automático (la GPU si hay una que codifique, si no la CPU)", "cpu": "Solo CPU"}

# Tasa de bits del video: calidad constante (lo de siempre) o una tasa fija, variable o constante.
RATE_LABELS = {"quality": "Calidad constante (recomendada)",
               "vbr": "Tasa de bits variable (VBR)",
               "cbr": "Tasa de bits constante (CBR)"}
_RATE_BY_CODEC = {"h264": ("quality", "vbr", "cbr"), "hevc": ("quality", "vbr", "cbr"),
                  "av1": ("quality", "vbr"), "vp9": ("quality", "vbr")}
# bits por píxel y fotograma para la tasa sugerida (H.264 ≈ 8 Mbps en 1080p a 30 fps; los modernos piden ~60 %)
_BPP = {"h264": 0.13, "hevc": 0.08, "av1": 0.07, "vp9": 0.08}

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def preset_options(name: str) -> Dict:
    """Argumentos básicos para render_project según el preset (si no existe, usa el estándar)."""
    opts = dict(PRESETS.get(name) or PRESETS[DEFAULT_PRESET])
    opts.pop("codec", None)
    return opts


def preset_codec(name: str) -> str:
    return (PRESETS.get(name) or PRESETS[DEFAULT_PRESET]).get("codec", "h264")


def preset_fits(name: str, ext: Optional[str]) -> bool:
    """Si ese preset vale para ese formato (ProRes solo en MOV, VP9 solo en WebM, GIF solo en .gif…)."""
    if ext is None or formats.is_audio_only(ext):
        return True
    return preset_codec(name) in formats.VIDEO_CODECS.get(ext.lower(), ("h264",))


def available_presets(profile: Optional[HardwareProfile] = None, mode: str = "auto",
                      ext: Optional[str] = None) -> List[str]:
    """Presets que se pueden ofrecer (con `ext`, solo los de ese formato). Sin perfil de hardware todavía: los que
    FFmpeg trae siempre (H.264, ProRes, GIF)."""
    if profile is None:
        codecs = {"h264", "prores", "gif"}
    else:
        codecs = set(profile.available_codecs(allow_gpu=mode != "cpu"))
    names = [n for n in PRESETS if preset_codec(n) in codecs and preset_fits(n, ext)]
    if not names and ext and not formats.is_audio_only(ext):          # el formato pide un códec que no hay
        return []
    return names or [n for n in PRESETS if preset_codec(n) == "h264"]


def rate_modes(name: str) -> List[str]:
    """Modos de tasa de bits de ese preset ([] = no aplica: ProRes y GIF tienen la suya)."""
    return list(_RATE_BY_CODEC.get(preset_codec(name), ()))


def suggested_kbps(width: int, height: int, fps: float, name: str) -> int:
    """Tasa de bits de video sugerida para esa imagen y ese códec, redondeada a 0,5 Mbps (mínimo 1 Mbps)."""
    bpp = _BPP.get(preset_codec(name), 0.13)
    kbps = width * height * max(1.0, min(fps, 120.0)) * bpp / 1000.0
    return int(max(1000, round(kbps / 500.0) * 500))


def estimate_mb(video_kbps: float, audio_kbps: float, seconds: float) -> float:
    """Peso aproximado del archivo en MB con una tasa de bits fija."""
    return max(0.0, (video_kbps + audio_kbps) * seconds / 8.0 / 1000.0)


def render_options(name: str, profile: Optional[HardwareProfile] = None, mode: str = "auto",
                   rate: Optional[Dict] = None, audio_kbps: Optional[int] = None,
                   audio_rate: Optional[int] = None, audio_channels: Optional[int] = None,
                   audio_bits: Optional[int] = None) -> Dict:
    """
    Argumentos completos para render_project: preset + codificador elegido (el de la GPU si funciona) + la
    decodificación en esa misma GPU. Reparto: la GPU decodifica y codifica, la CPU compone capas y efectos.
    Con GPU se añade `fallback_video_args` (CPU) por si el codificador falla a mitad de camino.
    `rate`: {"mode": "vbr"|"cbr", "kbps", "max_kbps"} (solo si el preset lo admite); `audio_kbps`: tasa del sonido;
    `audio_rate` 44100, `audio_channels` 1 (mono) y `audio_bits` 24 solo se pasan si cambian lo de siempre.
    """
    opts = preset_options(name)
    codec = preset_codec(name)
    if rate and rate.get("mode") not in rate_modes(name):
        rate = None
    if audio_kbps:
        opts["audio_bitrate"] = f"{int(audio_kbps)}k"
    if audio_rate and int(audio_rate) != formats.SAMPLE_RATES[0]:
        opts["audio_rate"] = int(audio_rate)
    if audio_channels == 1:
        opts["audio_channels"] = 1
    if audio_bits == 24:
        opts["audio_bits"] = 24
    if codec == "gif":
        return opts                                       # el GIF lo arma el motor (paleta), sin codificador aparte
    encoder = choose_encoder(codec, profile, mode)
    opts["video_args"] = video_codec_args(encoder, opts["crf"], opts["preset"], rate=rate)
    if encoder_family(encoder):
        # decodificar en la GPU solo si su codificador ya demostró que el driver responde (prueba hecha al detectar)
        hw = decode_args(profile, mode, encoder)
        if hw:
            opts["hwaccel_args"] = hw
        opts["fallback_video_args"] = video_codec_args(CPU_ENCODERS[codec], opts["crf"], opts["preset"], rate=rate)
    return opts


def encoder_label(name: str, profile: Optional[HardwareProfile] = None, mode: str = "auto") -> str:
    """Texto para el resumen del diálogo: «H.264 · NVENC (GPU NVIDIA)», «H.265 (HEVC) · AMF (GPU AMD)» o «H.264 · CPU»."""
    codec = preset_codec(name)
    fam = encoder_family(choose_encoder(codec, profile, mode))
    return f"{CODEC_LABELS[codec]} · " + (FAMILY_LABELS[fam] if fam else "CPU")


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
    """Pone la extensión de salida cambiando la que ya tuviera si era de salida (.mp4, .mov…); si no, la añade."""
    base, old = os.path.splitext(path)
    if old.lower() in _OUTPUT_EXTS:
        path = base
    return path + ext


def suggest_output(project_name: str, folder: str, ext: str = ".mp4") -> str:
    return unique_path(os.path.join(folder, safe_filename(project_name) + ext))
