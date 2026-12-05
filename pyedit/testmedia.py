"""Medios de referencia que genera el propio programa (SIN Qt): barras SMPTE HD con tono de 1 kHz."""
from __future__ import annotations

import os
import subprocess

from .core import NO_WINDOW, EditorError, _bin


def make_bars_and_tone(path: str, seconds: float = 10.0, width: int = 1920, height: int = 1080, fps: float = 30.0) -> str:
    """Crea un video de barras SMPTE con un tono de referencia de 1 kHz (-20 dBFS) y devuelve su ruta."""
    width, height = max(2, width // 2 * 2), max(2, height // 2 * 2)
    seconds = max(1.0, float(seconds))
    out = os.path.abspath(path)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    cmd = [_bin("ffmpeg"), "-y", "-loglevel", "error",
           "-f", "lavfi", "-i", f"smptehdbars=size={width}x{height}:rate={fps:g}",
           "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000",
           "-af", "volume=-20dB", "-t", f"{seconds:g}",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "2", out]
    try:
        subprocess.run(cmd, capture_output=True, check=True, timeout=120, **NO_WINDOW)
    except subprocess.CalledProcessError as exc:
        raise EditorError("No se pudieron crear las barras y el tono: " + (exc.stderr or b"").decode("utf-8", "replace")[-300:])
    except subprocess.TimeoutExpired:
        raise EditorError("Crear las barras y el tono tardó demasiado.")
    return out
