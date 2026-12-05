"""
Formato de video propio «.cat» (SIN Qt).

Un archivo `.cat` es un video **Matroska** (mismo contenedor que .mkv) con la marca de Cat Cinema Studio Pro:

* etiquetas propias: CAT_FORMAT (versión del formato), CAT_APP, CAT_CREATED y el título de la secuencia;
* opcionalmente, el **proyecto** (.ccsp) incrustado como adjunto, de modo que desde el video exportado se puede
  recuperar la secuencia para seguir editándola.

Ventajas: admite H.264/H.265/AV1 y audio AAC, se puede buscar rápido en el video, y como es Matroska por dentro,
cualquier copia renombrada a `.mkv` abre en otros programas. El editor lo lee y lo escribe sin conversiones.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from typing import Dict, List, Optional

CAT_EXT = ".cat"
CAT_FORMAT_VERSION = "1"
CAT_APP = "Cat Cinema Studio Pro"
EMBEDDED_PROJECT_NAME = "proyecto.ccsp"

from .core import NO_WINDOW


def is_cat_path(path: str) -> bool:
    return str(path).lower().endswith(CAT_EXT)


def container_args(output: str, title: str = "", project_file: Optional[str] = None,
                   created: Optional[str] = None) -> List[str]:
    """Argumentos de FFmpeg del contenedor según la extensión de salida (.cat → Matroska con etiquetas)."""
    if not is_cat_path(output):
        return ["-movflags", "+faststart"]
    created = created or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    args = ["-f", "matroska",
            "-metadata", f"CAT_FORMAT={CAT_FORMAT_VERSION}",
            "-metadata", f"CAT_APP={CAT_APP}",
            "-metadata", f"CAT_CREATED={created}"]
    if title:
        args += ["-metadata", f"title={title}"]
    if project_file:
        args += ["-attach", project_file,
                 "-metadata:s:t", "mimetype=application/json",
                 "-metadata:s:t", f"filename={EMBEDDED_PROJECT_NAME}"]
    return args


def read_info(path: str, runner=None) -> Optional[Dict]:
    """Etiquetas de un .cat: {'format','app','created','title','has_project'}; None si no es un .cat válido."""
    run = runner or _run
    try:
        out = run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path])
        data = json.loads(out)
    except Exception:                          # noqa: BLE001 - archivo ilegible = "no es un .cat"
        return None
    fmt = data.get("format", {})
    if "matroska" not in str(fmt.get("format_name", "")):
        return None
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    if "cat_format" not in tags:
        return None
    has_project = any(s.get("codec_type") == "attachment"
                      and (s.get("tags") or {}).get("filename") == EMBEDDED_PROJECT_NAME
                      for s in data.get("streams", []))
    return {"format": tags.get("cat_format", ""), "app": tags.get("cat_app", ""),
            "created": tags.get("cat_created", ""), "title": tags.get("title", ""), "has_project": has_project}


def extract_project(path: str, dest: str, runner=None) -> Optional[str]:
    """Saca el proyecto incrustado y lo guarda en `dest` (.ccsp). Devuelve la ruta o None si no tiene proyecto."""
    info = read_info(path, runner)
    if not info or not info["has_project"]:
        return None
    run = runner or _run
    with tempfile.TemporaryDirectory(prefix="cat_") as work:
        tmp = os.path.join(work, EMBEDDED_PROJECT_NAME)
        try:
            run(["ffmpeg", "-v", "error", "-y", f"-dump_attachment:t:0", tmp, "-i", os.path.abspath(path),
                 "-t", "0", "-f", "null", "-"], cwd=work)
        except Exception:                      # noqa: BLE001
            return None
        if not os.path.isfile(tmp):
            return None
        os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
        with open(tmp, "rb") as src, open(dest, "wb") as dst:
            dst.write(src.read())
    return dest


def _run(cmd: List[str], cwd: Optional[str] = None) -> str:
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                         timeout=60, **NO_WINDOW)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip()[-300:])
    return res.stdout
