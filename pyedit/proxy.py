"""
Proxies (SIN Qt): copias ligeras de los videos para que la vista previa vaya fluida con 4K / HEVC / H.264 pesado.

  * El proxy es SOLO para el monitor de programa. La exportación siempre usa los archivos originales.
  * Mismo número de fotogramas y misma duración que el original (no se cambia el fps), así los
    cortes caen en el mismo sitio.
  * GOP corto y sin fotogramas B → saltar por la línea de tiempo y reproducir hacia atrás es rápido.
  * Se codifica con la GPU (NVENC, AMF o Quick Sync) si el perfil de hardware lo permite; si falla o no hay GPU,
    libx264.
  * Los proxies viven en la carpeta de caché y se reutilizan entre sesiones (clave = ruta + fecha + tamaño).
"""
from __future__ import annotations

import hashlib
import logging
import os
import queue
import subprocess
import threading
from typing import Callable, Dict, List, Optional

from .core import NO_WINDOW, _bin
from . import hardware
from .hardware import HardwareProfile, get_profile
from .project import AUDIO_EXTS, IMAGE_EXTS

PROXY_HEIGHTS = (360, 540, 720, 1080)
DEFAULT_PROXY_HEIGHT = 540
_GOP = 15

NONE, QUEUED, WORKING, READY, FAILED = "none", "queued", "working", "ready", "failed"


def proxyable(path: str) -> bool:
    """Solo los videos necesitan proxy (no imágenes ni audio)."""
    low = path.lower()
    return not low.endswith(IMAGE_EXTS) and not low.endswith(AUDIO_EXTS)


def proxy_path(folder: str, src: str, height: int = DEFAULT_PROXY_HEIGHT) -> str:
    """Ruta donde vive (o vivirá) el proxy. Cambia si el original cambia de tamaño o de fecha."""
    try:
        st = os.stat(src)
        stamp = f"{st.st_mtime_ns}|{st.st_size}"
    except OSError:
        stamp = "?"
    key = hashlib.sha1(f"{os.path.abspath(src)}|{stamp}|{height}".encode("utf-8")).hexdigest()[:16]
    stem = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in os.path.splitext(os.path.basename(src))[0])[:40]
    return os.path.join(folder, f"{stem}_{key}_{height}p.mp4")


def _gpu_proxy_args(encoder: str) -> List[str]:
    """Codificación rápida del proxy en la GPU de cada marca (calidad de sobra para editar)."""
    if encoder == "h264_amf":
        return ["-c:v", encoder, "-usage", "transcoding", "-quality", "speed", "-rc", "cqp", "-qp_i", "26",
                "-qp_p", "28"]
    if encoder == "h264_qsv":
        return ["-c:v", encoder, "-preset", "veryfast", "-global_quality", "27"]
    return ["-c:v", "h264_nvenc", "-preset", "p3", "-tune", "ll", "-rc", "vbr", "-cq", "27", "-b:v", "0"]


def build_proxy_command(src: str, out: str, height: int = DEFAULT_PROXY_HEIGHT, gpu: bool = False,
                        threads: int = 0, encoder: str = "h264_nvenc",
                        hwaccel: Optional[List[str]] = None) -> List[str]:
    """Comando de FFmpeg para crear el proxy. gpu=True decodifica y codifica en la GPU: `encoder` (h264_nvenc,
    h264_amf o h264_qsv) y `hwaccel` (por defecto NVDEC). `threads` (>0) limita los hilos: los proxies se hacen de
    fondo mientras editas, así que no deben quedarse con todo el procesador."""
    cmd = [_bin("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error", "-nostdin"]
    if threads > 0:
        cmd += ["-threads", str(int(threads))]                      # decodificar
    if gpu:
        cmd += list(hwaccel) if hwaccel is not None else ["-hwaccel", "cuda"]
    pix = "nv12" if gpu and encoder == "h264_qsv" else "yuv420p"    # Quick Sync solo recibe NV12
    cmd += ["-i", os.path.abspath(src), "-map", "0:v:0", "-map", "0:a:0?",
            "-vf", f"scale=-2:'min(ih,{int(height)})',format={pix}"]
    if gpu:
        cmd += _gpu_proxy_args(encoder) + ["-g", str(_GOP), "-bf", "0"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-tune", "fastdecode", "-crf", "26",
                "-g", str(_GOP), "-bf", "0"]
    if threads > 0:
        cmd += ["-threads", str(int(threads)), "-filter_threads", str(int(threads))]     # escalar y codificar
    cmd += ["-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000", "-movflags", "+faststart", out]
    return cmd


def _run(cmd: List[str]) -> "subprocess.CompletedProcess":
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=3600, **NO_WINDOW)


class ProxyManager:
    """Cola de proxies en un hilo de fondo. Todos los métodos son seguros de llamar desde la interfaz."""

    def __init__(self, folder: str, height: int = DEFAULT_PROXY_HEIGHT,
                 profile: Callable[[], Optional[HardwareProfile]] = get_profile,
                 mode: Callable[[], str] = lambda: "auto",
                 runner: Callable[[List[str]], "subprocess.CompletedProcess"] = _run):
        self.folder = folder
        self.height = height if height in PROXY_HEIGHTS else DEFAULT_PROXY_HEIGHT
        self._profile = profile
        self._mode = mode
        self._run = runner
        os.makedirs(folder, exist_ok=True)
        self._lock = threading.Lock()
        self._state: Dict[str, str] = {}
        self._updates: List[str] = []
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._stop = False

    # ---- consulta -----------------------------------------------------------------

    def set_height(self, height: int) -> None:
        if height in PROXY_HEIGHTS:
            with self._lock:
                self.height = height
                self._state = {k: v for k, v in self._state.items() if v in (QUEUED, WORKING)}

    def path_for(self, src: str) -> str:
        return proxy_path(self.folder, src, self.height)

    def state(self, src: str) -> str:
        if not proxyable(src):
            return NONE
        out = self.path_for(src)
        if os.path.isfile(out) and os.path.getsize(out) > 0:
            return READY
        with self._lock:
            return self._state.get(os.path.abspath(src), NONE)

    def proxy_for(self, src: str) -> Optional[str]:
        """Ruta del proxy si ya está listo, si no None."""
        return self.path_for(src) if self.state(src) == READY else None

    def resolve(self, src: str, use_proxy: bool) -> str:
        """Lo que debe abrir el reproductor: el proxy si se pidió y existe; si no, el original."""
        if use_proxy:
            found = self.proxy_for(src)
            if found:
                return found
        return src

    def pending(self) -> int:
        with self._lock:
            return sum(1 for v in self._state.values() if v in (QUEUED, WORKING))

    def drain_updates(self) -> List[str]:
        with self._lock:
            out, self._updates = self._updates, []
        return out

    # ---- pedir --------------------------------------------------------------------

    def request(self, src: str) -> str:
        """Encola el proxy de un video (si no existe ya). Devuelve el estado resultante."""
        src = os.path.abspath(src)
        if not proxyable(src) or not os.path.isfile(src):
            return NONE
        current = self.state(src)
        if current in (READY, QUEUED, WORKING):
            return current
        with self._lock:                                         # NONE o FAILED: (re)intentar
            self._state[src] = QUEUED
            self._ensure_thread()
        self._queue.put(src)
        return QUEUED

    def request_many(self, paths: List[str]) -> int:
        count = 0
        for p in paths:
            if self.request(p) == QUEUED:
                count += 1
        return count

    def shutdown(self) -> None:
        self._stop = True
        self._queue.put(None)

    # ---- hilo ---------------------------------------------------------------------

    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop = False
            self._thread = threading.Thread(target=self._work, name="proxy-worker", daemon=True)
            self._thread.start()

    def _set(self, src: str, state: str) -> None:
        with self._lock:
            self._state[src] = state
            if state in (READY, FAILED):
                self._updates.append(src)

    def _work(self) -> None:
        while not self._stop:
            src = self._queue.get()
            if src is None:
                break
            self._set(src, WORKING)
            try:
                ok = self._make(src)
            except Exception:                                   # noqa: BLE001 - un archivo malo no mata la cola
                logging.exception("Falló el proxy de %s", src)
                ok = False
            self._set(src, READY if ok else FAILED)

    def _make(self, src: str) -> bool:
        out = self.path_for(src)
        part = out + ".part.mp4"
        prof = self._profile()
        encoder = prof.gpu_encoder("h264") if prof is not None and self._mode() != "cpu" else None
        hwaccel = hardware.decode_args(prof, "auto", encoder) if encoder else []
        use_gpu = bool(encoder)
        for gpu in ([True, False] if use_gpu else [False]):
            try:
                os.remove(part)
            except OSError:
                pass
            from .budget import current
            res = self._run(build_proxy_command(src, part, self.height, gpu=gpu, threads=current().proxy_threads,
                                                encoder=encoder or "h264_nvenc", hwaccel=hwaccel).copy())
            if getattr(res, "returncode", 1) == 0 and os.path.isfile(part) and os.path.getsize(part) > 0:
                os.replace(part, out)
                logging.info("Proxy listo (%s): %s", "GPU" if gpu else "CPU", out)
                return True
            logging.warning("Proxy %s falló: %s", "por GPU" if gpu else "por CPU", (getattr(res, "stderr", "") or "")[-300:])
        try:
            os.remove(part)
        except OSError:
            pass
        return False
