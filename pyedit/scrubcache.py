"""Caché de arrastre (SIN Qt): una versión pequeña de TODA la secuencia para que arrastrar el cabezal sea inmediato.

Cómo funciona:

* en segundo plano, un FFmpeg de prioridad baja y un hilo por archivo compone la secuencia a ~384 px y 15 imágenes por segundo
  (JPEG, unos 7 KB cada una: 10 minutos ≈ 70 MB). Es la misma composición que la exportación, solo que pequeña;
* al arrastrar, el monitor enseña al instante la imagen de esta caché y, en cuanto llega, el fotograma nítido;
* al editar solo se rehace el tramo que cambió (los clips tocados, antes y después del cambio); lo demás se conserva;
* espera a que dejes de editar (`IDLE_S`) y se detiene mientras se reproduce: nunca compite con lo que estás haciendo.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import asdict
from typing import Callable, Dict, List, Optional, Tuple

from .core import NO_WINDOW, EditorError
from .kinds import SOUND
from .project import Project, build_render_command

SCRUB_WIDTH = 384             # lado mayor de las imágenes de la caché (horizontal 384×216, vertical 216×384)
SCRUB_RATE = 15.0             # imágenes por segundo de secuencia
SCRUB_BUDGET = 160 << 20      # bytes como mucho (si la secuencia es muy larga, se guardan menos por segundo)
IDLE_S = 0.8                  # se empieza a componer cuando llevas este tiempo sin editar
CHUNK_S = 20.0                # segundos de secuencia por cada FFmpeg
JPEG_BYTES = 8 << 10          # tamaño típico de una imagen (para calcular cuántas caben)
LOW_PRIORITY = 0x00004000 if os.name == "nt" else 0       # BELOW_NORMAL_PRIORITY_CLASS


def split_jpegs(buf: bytearray) -> List[bytes]:
    """Saca de `buf` las imágenes JPEG completas (SOI … EOI) y deja en él lo que falta por llegar."""
    out: List[bytes] = []
    while True:
        soi = buf.find(b"\xff\xd8")
        if soi < 0:
            buf.clear()
            return out
        eoi = buf.find(b"\xff\xd9", soi + 2)
        if eoi < 0:
            if soi:
                del buf[:soi]
            return out
        out.append(bytes(buf[soi:eoi + 2]))
        del buf[:eoi + 2]


def gentle_command(cmd: List[str], rate: float) -> List[str]:
    """El comando de composición en crudo convertido en uno ligero: un hilo por cada archivo que se decodifica y por
    el grafo de filtros, y la salida en JPEG pequeño a `rate` imágenes por segundo."""
    i = len(cmd) - 1 - cmd[::-1].index("-f")        # «-f rawvideo -pix_fmt rgb24» de la salida
    j = cmd.index("-t", i)
    out: List[str] = [cmd[0], "-filter_complex_threads", "1"]
    for arg in cmd[1:i]:
        if arg == "-i":
            out += ["-threads", "1"]
        out.append(arg)
    return out + ["-r", f"{rate:.4f}", "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "5", "-threads", "1"] + cmd[j:]


def _clip_map(project: Project) -> Dict[str, dict]:
    """Los clips que se VEN (el sonido no cambia la imagen: subir un volumen no rehace nada)."""
    return {c.id: asdict(c) for c in project.clips if c.kind not in SOUND}


def _globals(project: Project) -> tuple:
    """Lo que cambia la imagen de TODA la secuencia (formato, pistas, secuencias anidadas)."""
    return (project.width, project.height, round(project.fps, 4),
            tuple((t.kind, t.enabled, getattr(t, "solo", False)) for t in project.tracks),
            repr(sorted(project.sequences.items())) if project.sequences else "")


def _span(d: dict) -> Tuple[float, float]:
    speed = d.get("speed") or 1.0
    start = float(d.get("start", 0.0))
    dur = (float(d.get("src_out", 0.0)) - float(d.get("src_in", 0.0))) / max(speed, 1e-6)
    pad = 0.0
    for key in ("trans_in", "trans_out"):            # una transición mira también al clip vecino
        pad = max(pad, float((d.get(key) or {}).get("dur", 0.0) or 0.0))
    return start - pad, start + dur + pad


def changed_ranges(old: Dict[str, dict], new: Dict[str, dict]) -> List[Tuple[float, float]]:
    """Tramos de la secuencia (s) cuya imagen puede haber cambiado entre dos estados de sus clips."""
    out = []
    for cid in set(old) | set(new):
        a, b = old.get(cid), new.get(cid)
        if a == b:
            continue
        for d in (a, b):
            if d is not None:
                out.append(_span(d))
    return out


class ScrubCache:
    """Imágenes pequeñas de la secuencia, por índice k (instante k / rate). Segura entre hilos."""

    def __init__(self, width: int = SCRUB_WIDTH, rate: float = SCRUB_RATE, budget: int = SCRUB_BUDGET,
                 source: Optional[Callable[[], Optional[Project]]] = None):
        self.width = width
        self.base_rate = rate
        self.rate = rate
        self.budget = budget
        self.source = source                       # da una COPIA del proyecto actual cuando hace falta componer
        self.frames: Dict[int, bytes] = {}
        self._clips: Optional[Dict[str, dict]] = None
        self._globals: Optional[tuple] = None
        self._duration = 0.0
        self._lock = threading.RLock()
        self._edit_rev = 0                         # sube con cada cambio: lo que llega de antes se descarta
        self._last_edit = 0.0
        self._paused = False
        self._focus = 0.0                          # instante desde el que se compone primero (el cabezal)
        self._proc: Optional[subprocess.Popen] = None
        self._stop = False
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.stats = {"jobs": 0, "images": 0}

    # ---- estado ----------------------------------------------------------------------------------------------------

    def touch(self, project: Project) -> None:
        """La secuencia cambió (o es la primera vez): se olvida solo lo que ya no vale y se recompone más tarde."""
        clips, glob = _clip_map(project), _globals(project)
        with self._lock:
            self._duration = project.duration
            if self._clips is None or glob != self._globals:
                self.frames.clear()
                rate = self.base_rate
                est = project.duration * rate * JPEG_BYTES
                if est > self.budget:                    # muy larga: menos imágenes por segundo, mismo presupuesto
                    rate = max(4.0, self.budget / max(1.0, project.duration * JPEG_BYTES))
                self.rate = rate
            else:
                ranges = changed_ranges(self._clips, clips)
                if not ranges:
                    return
                for a, b in ranges:
                    for k in range(max(0, int(a * self.rate) - 1), int(b * self.rate) + 2):
                        self.frames.pop(k, None)
            last = int(project.duration * self.rate) + 1
            for k in [k for k in self.frames if k > last]:
                del self.frames[k]
            self._clips, self._globals = clips, glob
            self._edit_rev += 1
            self._last_edit = time.monotonic()
            self._kill()
        self._ensure_thread()
        self._wake.set()

    def get(self, t: float) -> Optional[bytes]:
        with self._lock:
            return self.frames.get(int(round(max(0.0, t) * self.rate)))

    def coverage(self) -> float:
        with self._lock:
            total = int(self._duration * self.rate) + 1
            return min(1.0, len(self.frames) / max(1, total))

    def set_focus(self, t: float) -> None:
        self._focus = max(0.0, t)

    def pause(self, on: bool) -> None:
        """Mientras se reproduce no se compone nada (la reproducción tiene prioridad)."""
        with self._lock:
            self._paused = bool(on)
            if on:
                self._kill()
        if not on:
            self._wake.set()

    def shutdown(self) -> None:
        self._stop = True
        with self._lock:
            self._kill()
        self._wake.set()

    def _kill(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    # ---- composición en segundo plano ------------------------------------------------------------------------------

    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, name="scrub-cache", daemon=True)
            self._thread.start()

    def _missing(self) -> Optional[Tuple[int, int]]:
        """El siguiente tramo sin imágenes (k0, k1), empezando por el cabezal y luego desde el principio."""
        with self._lock:
            last = int(self._duration * self.rate)
            if last <= 0:
                return None
            focus = min(last, int(self._focus * self.rate))
            limit = int(CHUNK_S * self.rate)
            for begin, end in ((focus, last), (0, focus)):
                k = begin
                while k <= end and k in self.frames:
                    k += 1
                if k <= end:
                    k1 = k
                    while k1 + 1 <= end and (k1 + 1) not in self.frames and k1 + 1 - k < limit:
                        k1 += 1
                    return k, k1
            return None

    def _loop(self) -> None:
        while not self._stop:
            self._wake.wait(timeout=1.0)
            self._wake.clear()
            while not self._stop:
                wait = IDLE_S - (time.monotonic() - self._last_edit)
                if wait > 0:
                    time.sleep(min(wait, 0.2))
                    continue
                if self._paused:
                    break
                span = self._missing()
                if span is None or self.source is None:
                    break
                project = self.source()
                if project is None:
                    break
                with self._lock:
                    rev = self._edit_rev
                self._render(project, span[0], span[1], rev)

    def _render(self, project: Project, k0: int, k1: int, rev: int) -> None:
        rate = self.rate
        a, b = k0 / rate, min(project.duration, (k1 + 1) / rate)
        if b - a <= 1e-3:
            with self._lock:
                self.frames.setdefault(k0, b"")
            return
        workdir = tempfile.mkdtemp(prefix="pyedit_scrub_")
        proc: Optional[subprocess.Popen] = None
        try:
            try:
                cmd, _ = build_render_command(project, "pipe:1", workdir, scale=min(1.0, self.width / max(1, project.width, project.height)),
                                              in_out=(a, b), stream="video")
            except EditorError:
                with self._lock:                         # tramo vacío: negro (se enseña el fotograma exacto)
                    for k in range(k0, k1 + 1):
                        self.frames.setdefault(k, b"")
                return
            cmd = gentle_command(cmd, rate)
            flags = dict(NO_WINDOW)
            if LOW_PRIORITY:
                flags["creationflags"] = flags.get("creationflags", 0) | LOW_PRIORITY
            with self._lock:
                if self._stop or self._paused or rev != self._edit_rev:
                    return
                self._proc = subprocess.Popen(cmd, cwd=workdir, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                              **flags)
                proc = self._proc
            self.stats["jobs"] += 1
            buf = bytearray()
            k = k0
            while True:
                data = proc.stdout.read(65536)
                if not data:
                    break
                buf += data
                for img in split_jpegs(buf):
                    with self._lock:
                        if rev != self._edit_rev:
                            break
                        if k <= k1:
                            self.frames[k] = img
                            self.stats["images"] += 1
                    k += 1
            proc.wait(timeout=5)
            with self._lock:
                if rev == self._edit_rev and proc.returncode == 0:
                    for kk in range(k, k1 + 1):           # el final de la secuencia puede dar una imagen menos
                        self.frames.setdefault(kk, self.frames.get(k - 1, b""))
        except Exception:                                 # noqa: BLE001 - la caché es una ayuda: nunca rompe nada
            with self._lock:
                for kk in range(k0, k1 + 1):
                    self.frames.setdefault(kk, b"")
        finally:
            self._proc = None
            if proc is not None and proc.stdout is not None:
                proc.stdout.close()
            shutil.rmtree(workdir, ignore_errors=True)
