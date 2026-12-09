"""
pyedit.formats - formatos de salida (SIN Qt): el contenedor, los códecs de video que admite y el audio que lleva.

Una sola fuente para el motor, la mejora de video, el diálogo Exportar y la conexión para agentes:

* Video: MP4, MOV, MKV y WebM con sonido; GIF animado sin sonido.
* Solo audio: WAV y FLAC (sin pérdida), MP3 y M4A.

La tasa de bits del audio se elige (kbps); si no se dice, cada códec usa la suya de siempre. También la frecuencia
(48 kHz de siempre o 44,1 kHz), los canales (estéreo o mono) y la profundidad del PCM (16 o 24 bits).
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional, Sequence, Tuple

# códecs de video que admite cada contenedor (el primero es el que se usa si no se dice otro)
VIDEO_CODECS: Dict[str, Tuple[str, ...]] = {
    ".mp4": ("h264", "hevc", "av1"),
    ".mov": ("h264", "hevc", "prores"),
    ".mkv": ("h264", "hevc", "av1"),
    ".webm": ("vp9", "av1"),
    ".gif": ("gif",),
}
AUDIO_ONLY: Tuple[str, ...] = (".wav", ".flac", ".mp3", ".m4a")
OUTPUT_EXTS: Tuple[str, ...] = tuple(VIDEO_CODECS) + AUDIO_ONLY

# el sonido que acompaña al video (el GIF no lleva; ProRes en MOV lleva PCM sin pérdida)
_AUDIO_WITH_VIDEO = {".mp4": "aac", ".mov": "aac", ".mkv": "aac", ".webm": "opus"}
_AUDIO_ONLY_CODEC = {".wav": "pcm", ".flac": "flac", ".mp3": "mp3", ".m4a": "aac"}
DEFAULT_KBPS = {"aac": 192, "opus": 160, "mp3": 320}            # lo de siempre si no se elige otra
KBPS_CHOICES = (96, 128, 160, 192, 256, 320)
AUDIO_LABELS = {"aac": "AAC", "opus": "Opus", "mp3": "MP3", "pcm": "PCM 16 bits", "flac": "FLAC"}
_FASTSTART = (".mp4", ".mov", ".m4a")                           # el índice al principio: empieza a verse antes
GIF_MAX_FPS = 25.0                                              # el GIF cuenta en centésimas: 25 fps = 4 cs exactos
SAMPLE_RATES = (48000, 44100)                                   # la primera es la de siempre
BIT_DEPTHS = (16, 24)                                           # solo el PCM (WAV, y el sonido de ProRes)


def ext_of(path_or_ext: str) -> str:
    s = str(path_or_ext).lower()
    return s if s.startswith(".") and os.sep not in s and "/" not in s else os.path.splitext(s)[1]


def is_audio_only(path_or_ext: str) -> bool:
    return ext_of(path_or_ext) in AUDIO_ONLY


def is_gif(path_or_ext: str) -> bool:
    return ext_of(path_or_ext) == ".gif"


def is_prores(video_args: Optional[Sequence[str]]) -> bool:
    return bool(video_args) and "prores_ks" in video_args


def audio_codec(path_or_ext: str, video_args: Optional[Sequence[str]] = None) -> Optional[str]:
    """«aac», «opus», «mp3», «pcm», «flac» o None (el GIF no lleva sonido)."""
    ext = ext_of(path_or_ext)
    if ext in _AUDIO_ONLY_CODEC:
        return _AUDIO_ONLY_CODEC[ext]
    if ext == ".mov" and is_prores(video_args):
        return "pcm"
    return _AUDIO_WITH_VIDEO.get(ext, None if ext == ".gif" else "aac")


def has_bitrate(codec: Optional[str]) -> bool:
    """Si ese audio tiene tasa de bits a elegir (los sin pérdida no)."""
    return codec in DEFAULT_KBPS


def has_bit_depth(codec: Optional[str]) -> bool:
    """Si ese audio tiene profundidad a elegir (16 o 24 bits): solo el PCM."""
    return codec == "pcm"


def sample_rate(codec: Optional[str], rate=None) -> int:
    """La frecuencia que sale: la elegida si es válida; Opus siempre a 48 kHz."""
    try:
        rate = int(rate) if rate else 0
    except (TypeError, ValueError):
        rate = 0
    return SAMPLE_RATES[0] if (codec == "opus" or rate not in SAMPLE_RATES) else rate


def sample_args(output: str, rate=None, channels=None, video_args: Optional[Sequence[str]] = None) -> List[str]:
    """«-ar 48000» (lo de siempre), con «-ac 1» si se pide mono."""
    args = ["-ar", str(sample_rate(audio_codec(output, video_args), rate))]
    if channels == 1:
        args += ["-ac", "1"]
    return args


def kbps_of(bitrate, codec: Optional[str]) -> int:
    """«192k», 192 o None → 192 (None = la de siempre de ese códec)."""
    if bitrate in (None, "", 0):
        return DEFAULT_KBPS.get(codec or "", 192)
    text = str(bitrate).strip().lower().rstrip("k")
    try:
        return max(32, min(512, int(float(text))))
    except ValueError:
        return DEFAULT_KBPS.get(codec or "", 192)


def _codec_args(codec: Optional[str], bitrate, bits=None) -> List[str]:
    if codec is None:
        return ["-an"]
    if codec == "pcm":
        return ["-c:a", "pcm_s24le" if bits == 24 else "pcm_s16le"]
    if codec == "flac":
        return ["-c:a", "flac"]
    k = f"{kbps_of(bitrate, codec)}k"
    if codec == "opus":
        return ["-c:a", "libopus", "-b:a", k]
    if codec == "mp3":
        return ["-c:a", "libmp3lame", "-b:a", k]
    return ["-c:a", "aac", "-b:a", k]


def audio_args(output: str, bitrate=None, video_args: Optional[Sequence[str]] = None, bits=None) -> List[str]:
    """Argumentos del sonido que va con el video («-an» en el GIF)."""
    return _codec_args(audio_codec(output, video_args), bitrate, bits)


def audio_only_args(output: str, bitrate=None, bits=None) -> List[str]:
    """Argumentos del archivo de solo audio (la mezcla de la secuencia)."""
    return _codec_args(audio_codec(output), bitrate, bits)


def audio_label(output: str, bitrate=None, video_args: Optional[Sequence[str]] = None, bits=None) -> str:
    """«AAC 192 kbps», «PCM 16 bits», «PCM 24 bits», «FLAC», «Sin sonido»…"""
    codec = audio_codec(output, video_args)
    if codec is None:
        return "Sin sonido"
    if codec == "pcm":
        return f"PCM {24 if bits == 24 else 16} bits"
    name = AUDIO_LABELS[codec]
    return f"{name} {kbps_of(bitrate, codec)} kbps" if has_bitrate(codec) else name


def sound_text(rate=48000, channels=2) -> str:
    """«48 kHz estéreo», «44,1 kHz mono»."""
    khz = f"{int(rate) / 1000:g}".replace(".", ",")
    return f"{khz} kHz {'mono' if channels == 1 else 'estéreo'}"


def pcm_kbps(rate=48000, channels=2, bits=16) -> int:
    """Tasa del PCM sin comprimir (48 kHz, estéreo, 16 bits = 1536 kbps)."""
    return int(int(rate) * int(channels) * int(bits) / 1000)


def container_args(output: str, title: str = "") -> List[str]:
    """Argumentos del contenedor según la extensión de salida (el formato lo deduce FFmpeg de la extensión)."""
    args: List[str] = []
    if ext_of(output) in _FASTSTART:
        args += ["-movflags", "+faststart"]
    if title:
        args += ["-metadata", f"title={title}"]
    return args


def gif_chain(src: str, fps: float, out_label: str = "[gif]") -> str:
    """Video → GIF con una paleta por fotograma: buena imagen y memoria fija (no guarda el video entero)."""
    return (f"{src}fps={fps:.4f},split[gifa][gifb];[gifa]palettegen=stats_mode=single[gifp];"
            f"[gifb][gifp]paletteuse=new=1:dither=bayer:bayer_scale=4{out_label}")
