"""Exportación con mejora (SIN Qt): render de la secuencia a un intermedio + canalización de mejora.

Etapa 1: el motor de render normal genera la secuencia a su resolución nativa en un intermedio de alta calidad
         (solo el rango pedido; en «modo prueba», los primeros 5 s).
Etapa 2: la canalización decodifica el intermedio, limpia, reescala (IA o clásico), posprocesa y codifica el
         resultado final con el audio, usando el codificador que eligió el usuario (NVENC o CPU, con respaldo).

Sin mejora activada nada de esto se usa: `render_project` exporta en una sola pasada como siempre.
"""
from __future__ import annotations

import logging
import os
import tempfile
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .. import formats
from ..core import EditorError, probe
from ..project import Project, RenderCancelled, render_project
from . import models, system
from .config import TEST_SECONDS, EnhanceSettings, plan_for
from .gpu import GpuMonitor
from .pipeline import color_info, run_pipeline

ENHANCE_EXTS = (".mp4", ".mov", ".mkv")           # la etapa 2 copia el audio AAC del intermedio

STAGE1_SHARE = 0.15                        # la etapa 1 ocupa el primer 15 % de la barra de progreso
INTERMEDIATE_ARGS = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-pix_fmt", "yuv420p"]


def check_environment(settings: EnhanceSettings) -> None:
    """Falla pronto (antes de renderizar nada) y con un mensaje claro si falta algo para el motor elegido."""
    env = models.environment(check_ai=settings.engine == "ai")
    if not env["classic_ok"]:
        raise EditorError("Para la mejora hacen falta numpy y OpenCV:\n" + "\n".join(env["messages"]))
    if settings.engine == "ai" and not env["ai_ok"]:
        raise EditorError("La IA de la mejora (Cat AI) no está disponible:\n" + "\n".join(env["messages"]) +
                          "\n\nPuedes usar el motor «Clásico» (sin IA), que no necesita GPU.")


def effective_range(project: Project, in_out: Optional[Tuple[float, float]], test_mode: bool) -> Tuple[float, float]:
    """El rango real a exportar: todo, el rango marcado y, en modo prueba, solo los primeros TEST_SECONDS."""
    a, b = in_out if in_out else (0.0, project.duration)
    if test_mode:
        b = min(b, a + TEST_SECONDS)
    return a, b


def render_enhanced(project: Project, output: str, settings: EnhanceSettings,
                    on_progress: Optional[Callable[[float], None]] = None,
                    should_cancel: Optional[Callable[[], bool]] = None,
                    in_out: Optional[Tuple[float, float]] = None,
                    on_status: Optional[Callable[[str], None]] = None,
                    on_stats: Optional[Callable[[Dict], None]] = None,
                    enhancer=None, gpu_stats: Optional[Callable[[], Optional[dict]]] = None,
                    **options) -> str:
    settings = EnhanceSettings.from_dict(settings.to_dict())              # copia validada
    status = on_status or (lambda text: None)
    progress = on_progress or (lambda f: None)
    cancelled = should_cancel or (lambda: False)
    video_args: List[str] = list(options.get("video_args") or
                                 ["-c:v", "libx264", "-preset", options.get("preset", "medium"),
                                  "-crf", str(options.get("crf", 20)), "-pix_fmt", "yuv420p"])
    fallback: Optional[List[str]] = options.get("fallback_video_args")
    hwaccel = options.get("hwaccel_args") or []
    audio_bitrate = options.get("audio_bitrate") or "192k"

    if formats.ext_of(output) not in ENHANCE_EXTS:
        raise EditorError("La mejora de video exporta a MP4, MOV o MKV.")
    check_environment(settings)
    rng = effective_range(project, in_out, settings.test_mode)
    if rng[1] - rng[0] <= 1e-3:
        raise EditorError("El rango de exportación está vacío.")
    if settings.test_mode:
        status(f"Modo prueba: solo los primeros {rng[1] - rng[0]:.0f} s.")
    if options.get("scale", 1.0) != 1.0:
        status("La mejora usa la resolución completa de la secuencia (se ignora la escala del preset).")

    # el plan (tamaño final) se calcula con la secuencia entera; la etapa 1 siempre va a escala 1.0
    plan = plan_for(project.width // 2 * 2, project.height // 2 * 2, settings)
    if not plan.ok:
        raise EditorError(plan.message)
    status(plan.message)

    out = os.path.abspath(os.fspath(output))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    monitor: Optional[GpuMonitor] = None
    if settings.engine == "ai" and gpu_stats is None:
        monitor = GpuMonitor()
        if monitor.exe:
            monitor.start()
            gpu_stats = lambda: monitor.stats                              # noqa: E731
    if enhancer is None:
        enhancer = models.make_enhancer(settings.engine, status)
    system.keep_awake(settings.keep_awake)
    try:
        with tempfile.TemporaryDirectory(prefix="pyedit_enh_") as work:
            mid = os.path.join(work, "intermedio.mp4")
            status("Etapa 1 de 2: renderizando la secuencia a resolución nativa…")
            mid_args = INTERMEDIATE_ARGS + color_info(project.height)["tags"]
            render_project(project, mid, on_progress=lambda f: progress(f * STAGE1_SHARE),
                           should_cancel=cancelled, in_out=rng, video_args=mid_args,
                           hwaccel_args=hwaccel, audio_bitrate=audio_bitrate,
                           **{k: options[k] for k in ("audio_rate", "audio_channels") if options.get(k)})
            if cancelled():
                raise RenderCancelled("Exportación cancelada.")
            info = probe(mid)
            total_frames = max(1, round(info.duration * info.fps))
            plan = plan_for(info.width, info.height, settings)
            if not plan.ok:
                raise EditorError(plan.message)
            container = formats.container_args(out)

            def stage2(vargs: Sequence[str]) -> str:
                status(f"Etapa 2 de 2: mejorando a {plan.out_w}×{plan.out_h}…")
                return run_pipeline(mid, out, in_w=info.width, in_h=info.height, fps=info.fps,
                                    total_frames=total_frames, settings=settings, plan=plan, enhancer=enhancer,
                                    video_args=vargs, container=container, with_audio=info.has_audio,
                                    on_progress=lambda f: progress(STAGE1_SHARE + f * (1 - STAGE1_SHARE)),
                                    on_stats=on_stats, on_status=status, should_cancel=cancelled,
                                    gpu_stats=gpu_stats)

            try:
                result = stage2(video_args)
            except RenderCancelled:
                raise
            except EditorError as exc:
                if not fallback or fallback == video_args:
                    raise
                logging.warning("Falló el codificador por GPU en la mejora, reintentando con la CPU: %s", exc)
                status("El codificador por GPU falló: reintentando con la CPU…")
                result = stage2(fallback)
    finally:
        system.keep_awake(False)
        if monitor is not None:
            monitor.stop()
    progress(1.0)
    if settings.beep:
        system.beep()
    return result
