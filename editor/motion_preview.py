"""
Vista previa de Controles del clip en el monitor de programa (SIN Qt).

* Con el video en reproducción, QVideoWidget solo puede moverse y cambiar de tamaño: `live_rect` da ese rectángulo
  (posición y escala; la rotación y la opacidad no se ven en vivo).
* Con la reproducción en pausa, `render_still` dibuja EL FOTOGRAMA EXACTO con el mismo grafo de FFmpeg de la exportación
  (todas las pistas, rotación, opacidad…), así lo que ves es lo que se exporta.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from typing import Optional, Tuple

from pyedit import effects, motion
from pyedit.core import NO_WINDOW, _bin
from pyedit.project import EPS, Project, TClip, build_render_command


def fade_alpha(clip: TClip, t_local: float) -> float:
    """Cuánto se ve el clip por sus fundidos de entrada y salida en ese instante (0 = negro, 1 = entero)."""
    a = 1.0
    if clip.fade_in > EPS and t_local < clip.fade_in:
        a = min(a, max(0.0, t_local / clip.fade_in))
    left = clip.duration - t_local
    if clip.fade_out > EPS and left < clip.fade_out:
        a = min(a, max(0.0, left / clip.fade_out))
    return a


def clip_has_motion(clip: TClip, t_local: float) -> bool:
    """True si en ese instante el clip se ve distinto de «ajustado al encuadre, opaco»."""
    if clip.kind not in ("video", "image"):
        return False
    return (not motion.is_default_motion(clip)) or motion.is_animated(clip, "opacity") \
        or motion.value_at(clip, "opacity", t_local) < 0.999 or fade_alpha(clip, t_local) < 0.999


def any_motion_at(project: Project, t: float) -> bool:
    """True si algún clip visible en t tiene movimiento, opacidad distinta o EFECTOS (entonces el fotograma exacto difiere
    del que muestra el reproductor en vivo y hay que dibujarlo con el motor de exportación)."""
    for c in project.clips:
        if (c.kind in ("video", "image") and c.enabled and project.track_active(c.track)
                and c.start - EPS <= t < c.end - EPS
                and (clip_has_motion(c, t - c.start) or effects.has_video_effects(c))):
            return True
    return False


def needs_exact(clip: TClip, t_local: float) -> bool:
    """True si la vista en vivo no puede mostrarlo (rotación, opacidad)."""
    if clip.kind not in ("video", "image"):
        return False
    return (abs(motion.value_at(clip, "rotation", t_local)) > 1e-9 or motion.value_at(clip, "opacity", t_local) < 0.999
            or fade_alpha(clip, t_local) < 0.999 or effects.has_video_effects(clip))


def live_rect(clip: TClip, t_local: float) -> Optional[Tuple[float, float, float, float]]:
    """(x, y, ancho, alto) como fracción del encuadre donde dibujar el video en vivo. None = encuadre completo."""
    if clip.kind not in ("video", "image") or motion.is_default_motion(clip):
        return None
    tf = motion.transform_at(clip, t_local)
    sw, sh = tf["scale_w"] / 100.0, tf["scale"] / 100.0
    # centro de la imagen = P + S·(c − A)   (sin rotación)
    cx = 0.5 + tf["pos_x"] - tf["anchor_x"] * sw
    cy = 0.5 + tf["pos_y"] - tf["anchor_y"] * sh
    return cx - sw / 2, cy - sh / 2, sw, sh


def render_still(project: Project, t: float, width: int = 960) -> Optional[bytes]:
    """PNG del fotograma exacto de la secuencia en t, dibujado con el motor de exportación. None si no se pudo."""
    fps = max(project.fps, 1.0)
    t = round(t * fps) / fps                       # el fotograma entero (el mismo número que guarda el visor)
    t = min(max(t, 0.0), max(project.duration - 1.0 / fps, 0.0))
    if project.duration <= EPS:
        return None
    scale = min(1.0, width / max(project.width, 1))
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "f.mp4")
        try:
            cmd, _ = build_render_command(project, out, d, scale=scale, in_out=(t, min(t + 2.0 / fps, project.duration)),
                                          video_args=["-c:v", "libx264", "-preset", "ultrafast", "-crf", "16",
                                                      "-pix_fmt", "yuv420p"])
            # en la carpeta de trabajo: los textos van en archivos con ruta relativa (textfile=text1.txt)
            subprocess.run(cmd, cwd=d, capture_output=True, check=True, timeout=60, **NO_WINDOW)
            r = subprocess.run([_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-i", out, "-frames:v", "1",
                                "-f", "image2pipe", "-c:v", "png", "-"], capture_output=True, check=True, timeout=30,
                               **NO_WINDOW)
        except Exception:                                           # noqa: BLE001 - la vista previa nunca debe romper la app
            return None
        return r.stdout or None


def raw_clip_still(project: Project, clip_id: str, t: float, width: int = 960) -> Optional[bytes]:
    """PNG de UN clip tal como se ve en el programa (con su movimiento y opacidad) pero SIN efectos: para el gotero.
    Las demás pistas se quitan, así el color tomado es el del clip y no el de lo que tenga debajo."""
    clone = project.clone()
    clip = clone.clip(clip_id)
    if clip is None or clip.kind not in ("video", "image"):
        return None
    clone.clips = [clip]
    clip.effects = []
    clip.fade_in = clip.fade_out = 0.0
    clip.opacity = 1.0
    for key in ("opacity",):
        clip.motion.pop(key, None)
    return render_still(clone, t, width)
