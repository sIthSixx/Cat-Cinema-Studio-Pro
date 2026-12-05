"""Vista previa de UN fotograma de la mejora (SIN Qt): para ver el resultado antes de exportar todo."""
from __future__ import annotations

import os
import subprocess
import tempfile
from typing import Callable, Optional, Tuple

from ..core import EditorError, NO_WINDOW, probe
from ..project import Project, render_project
from . import models, post as _post
from .config import EnhanceSettings, plan_for
from .export import INTERMEDIATE_ARGS, check_environment
from .pipeline import color_info, decoder_command


def preview_frame(project: Project, t: float, settings: EnhanceSettings, enhancer=None,
                  on_status: Optional[Callable[[str], None]] = None):
    """Devuelve (original_bgr, mejorado_bgr) del fotograma de la secuencia en el tiempo `t`, con los ajustes dados."""
    import numpy as np
    status = on_status or (lambda text: None)
    settings = EnhanceSettings.from_dict(settings.to_dict())
    check_environment(settings)
    if project.duration <= 1e-3:
        raise EditorError("La secuencia está vacía.")
    plan = plan_for(project.width // 2 * 2, project.height // 2 * 2, settings)
    if not plan.ok:
        raise EditorError(plan.message)
    step = 1.0 / max(1.0, project.fps)
    a = max(0.0, min(float(t), project.duration - 2 * step))
    b = min(project.duration, a + max(3 * step, 0.1))
    with tempfile.TemporaryDirectory(prefix="pyedit_prev_") as work:
        mid = os.path.join(work, "fotograma.mp4")
        status("Preparando el fotograma…")
        render_project(project, mid, in_out=(a, b), video_args=INTERMEDIATE_ARGS + color_info(project.height)["tags"])
        info = probe(mid)
        cmd = decoder_command(mid)
        cmd[cmd.index("-f"):cmd.index("-f")] = ["-frames:v", "1"]
        raw = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **NO_WINDOW).stdout
    need = info.width * info.height * 3
    if len(raw) < need:
        raise EditorError("No se pudo leer el fotograma de la secuencia.")
    frame = np.frombuffer(raw[:need], np.uint8).reshape(info.height, info.width, 3).copy()
    plan = plan_for(info.width, info.height, settings)
    if enhancer is None:
        enhancer = models.make_enhancer(settings.engine, status)
    enhancer.ensure(settings.profile, plan.scale)
    status("Mejorando el fotograma…")
    clean = _post.denoise_frame(frame, settings.denoise)
    out = enhancer.enhance(clean, plan.out_w, plan.out_h)
    postproc = _post.make_post(plan.out_w, plan.out_h, settings.quality_dict())
    if postproc is not None:
        out = postproc.apply(out, clean)
    return frame, out
