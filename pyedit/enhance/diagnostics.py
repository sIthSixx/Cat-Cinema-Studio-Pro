"""Informe de diagnóstico de la mejora (SIN Qt): qué hay instalado, GPU, codificadores y ajustes. Para copiar y pegar."""
from __future__ import annotations

import platform
import subprocess
import sys
from typing import Optional

from ..core import NO_WINDOW
from . import models
from .config import EnhanceSettings
from .gpu import GpuMonitor


def _ffmpeg_version() -> str:
    try:
        out = subprocess.run(["ffmpeg", "-version"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             timeout=6, **NO_WINDOW).stdout
        return out.splitlines()[0] if out else "desconocido"
    except Exception:                                    # noqa: BLE001
        return "no encontrado"


def _module_version(name: str) -> str:
    try:
        mod = __import__(name)
        return str(getattr(mod, "__version__", "instalado"))
    except Exception:                                    # noqa: BLE001
        return "no instalado"


def build_report(settings: Optional[EnhanceSettings] = None, include_ai: bool = True) -> str:
    es = settings or EnhanceSettings()
    env = models.environment(check_ai=include_ai)
    lines = ["== Diagnóstico de la mejora de video ==",
             f"Sistema: {platform.platform()} · Python {sys.version.split()[0]}",
             f"FFmpeg: {_ffmpeg_version()}",
             f"numpy: {_module_version('numpy')} · OpenCV: {_module_version('cv2')}"]
    if include_ai:
        lines.append(f"PyTorch: {_module_version('torch')} · CUDA disponible: {'sí' if env['cuda'] else 'no'}"
                     + (f" · {env['gpu_name']} ({env['vram_gb']} GB)" if env["gpu_name"] else ""))
        lines.append(f"realesrgan/basicsr: {'sí' if env['realesrgan'] else 'no'}")
    smi = GpuMonitor().query()
    if smi:
        lines.append(f"nvidia-smi: {smi['name']} · {smi['temp']:.0f} °C · VRAM {smi['mem_used']:.0f}/{smi['mem_total']:.0f} MB"
                     f" · controlador {smi['driver']}")
    else:
        lines.append("nvidia-smi: no disponible (sin GPU NVIDIA o sin controlador)")
    status = models.model_status(es.profile, 2.0)
    lines.append(f"Modelo de IA ({es.profile}): {status['file']} — "
                 f"{'en disco' if status['present'] else 'no está en tus carpetas; se descarga la primera vez'}")
    lines.append(f"Motor clásico listo: {'sí' if env['classic_ok'] else 'no'} · IA lista: {'sí' if env['ai_ok'] else 'no'}")
    if env["messages"]:
        lines.append("Pendiente:")
        lines += [f"  - {m}" for m in env["messages"]]
    lines.append("Ajustes actuales: " + ", ".join(f"{k}={v}" for k, v in es.to_dict().items()))
    return "\n".join(lines)
