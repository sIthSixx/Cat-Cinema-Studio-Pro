"""
pyedit.preview - fotogramas de muestra con efectos (SIN Qt): miniaturas de los looks de Cat Color y fotograma «crudo» de un clip
para el gotero. Usa los mismos efectos y filtros que la exportación.
"""
from __future__ import annotations

import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Callable, Dict, List, Optional

from . import effects
from .core import NO_WINDOW, _bin


def extract_frame(path: str, t: float, out_png: str, width: int = 480) -> bool:
    """Guarda en `out_png` el fotograma del medio en el instante t (s), escalado a `width` de ancho."""
    cmd = [_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{max(t, 0):.3f}", "-i", path,
           "-frames:v", "1", "-vf", f"scale={width}:-2", out_png]
    try:
        subprocess.run(cmd, capture_output=True, check=True, timeout=30, **NO_WINDOW)
    except Exception:                                          # noqa: BLE001
        return False
    return os.path.isfile(out_png)


def apply_entries(src_png: str, entries: List[dict], out_png: str, width: int = 0, scale: float = 1.0) -> bool:
    """Aplica una lista de efectos de video a una imagen y guarda el resultado (PNG o JPG según la extensión)."""
    clip = SimpleNamespace(kind="video", effects=entries)
    parts, last = effects.video_chain(clip, "[in]", "p", effects.Ctx(1920, 1080, "25", 1.0, scale))
    graph = ";".join(["[0:v]format=yuva420p[in]"] + parts + [f"{last}format=rgb24[o]"]) if parts else "[0:v]format=rgb24[o]"
    if width:
        graph += f";[o]scale={width}:-2[o2]"
    cmd = [_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-i", src_png, "-filter_complex", graph,
           "-map", "[o2]" if width else "[o]", "-frames:v", "1", out_png]
    try:
        subprocess.run(cmd, capture_output=True, check=True, timeout=60, **NO_WINDOW)
    except Exception:                                          # noqa: BLE001
        return False
    return os.path.isfile(out_png)


def look_thumbnails(src_png: str, names: List[str], out_dir: str, width: int = 160, workers: int = 4,
                    on_done: Optional[Callable[[str, str], None]] = None) -> Dict[str, str]:
    """Miniatura de cada look de Cat Color sobre la imagen. Devuelve {nombre: ruta}. `on_done(nombre, ruta)` por cada una."""
    from . import catcolor
    os.makedirs(out_dir, exist_ok=True)
    result: Dict[str, str] = {}

    def one(name: str) -> None:
        entry = effects.new_entry("cat_color")
        catcolor.apply_look(entry, name)
        out = os.path.join(out_dir, f"look_{abs(hash(name)) % 10**8}.jpg")
        if apply_entries(src_png, [entry], out, width=width):
            result[name] = out
            if on_done:
                on_done(name, out)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, names))
    return result


def sample_png(png: bytes, fx: float, fy: float, block: int = 5) -> Optional[str]:
    """Color medio (#rrggbb) de un bloque de `block`×`block` píxeles en la posición relativa (fx, fy) de una imagen PNG.
    Para el gotero del croma: el clic sobre el monitor se convierte en fracciones del encuadre."""
    if not png or not (0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0):
        return None
    vf = (f"crop=w=min({block}\\,iw):h=min({block}\\,ih):x='min(max(iw*{fx:.5f}-{block // 2}\\,0)\\,iw-min({block}\\,iw))'"
          f":y='min(max(ih*{fy:.5f}-{block // 2}\\,0)\\,ih-min({block}\\,ih))',scale=1:1:flags=area,format=rgb24")
    cmd = [_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-f", "image2pipe", "-i", "pipe:0", "-vf", vf,
           "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    try:
        r = subprocess.run(cmd, input=png, capture_output=True, check=True, timeout=30, **NO_WINDOW)
    except Exception:                                          # noqa: BLE001
        return None
    if len(r.stdout) < 3:
        return None
    return "#{:02x}{:02x}{:02x}".format(*r.stdout[:3])
