"""
pyedit.media - miniaturas y ondas de audio con cache en disco (sin Qt).

La generacion se hace en un hilo de fondo para que la interfaz nunca se congele:
  * request(path)        pide miniatura + picos de audio de un archivo
  * thumb_path(path)     ruta del PNG de la miniatura (o None si aun no existe)
  * peaks(path)          lista de amplitudes 0..1 (PEAKS_PER_SECOND por segundo) o None
  * drain_updates()      archivos que acaban de quedar listos (para repintar)
  * subscribe()/drain_for(token)  lo mismo para widgets adicionales, sin quitarse los avisos entre sí
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import re
import subprocess
import threading
from typing import Dict, List, Optional, Set

from .core import NO_WINDOW, _bin
from .project import AUDIO_EXTS, IMAGE_EXTS

THUMB_HEIGHT = 90
PEAKS_PER_SECOND = 20
_PEAK_SAMPLE_RATE = 8000
_PEAK_BLOCK = _PEAK_SAMPLE_RATE // PEAKS_PER_SECOND          # 400 muestras por pico

STRIP_TILE_W = 160                 # miniaturas de la tira de fotogramas (la tira es una sola imagen con todas)
STRIP_TILE_H = 90
STRIP_MAX_FRAMES = 240
STRIP_COLS = 20

_PEAK_RE = re.compile(r"lavfi\.astats\.Overall\.Peak_level=(-?[\d.]+|-inf|inf|nan)")


def _run(cmd: List[str], timeout: float = 600) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, **NO_WINDOW)


def _probe_duration(path: str) -> float:
    from .core import probe
    return float(probe(path).duration)


def extract_thumbnail(path: str, out_png: str, height: int = THUMB_HEIGHT) -> bool:
    """Guarda un fotograma pequeño del archivo (cerca del inicio). True si quedo bien."""
    is_image = path.lower().endswith(IMAGE_EXTS)
    attempts = [[]] if is_image else [["-ss", "1.0"], []]      # si dura <1 s, reintenta desde 0
    for seek in attempts:
        cmd = [_bin("ffmpeg"), "-y", "-loglevel", "error", *seek, "-i", path,
               "-frames:v", "1", "-vf", f"scale=-2:{height}", out_png]
        try:
            _run(cmd, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if os.path.isfile(out_png) and os.path.getsize(out_png) > 0:
            return True
    return False


def extract_peaks(path: str) -> List[float]:
    """Amplitud maxima (0..1) cada 1/PEAKS_PER_SECOND s. Lista vacia si no hay audio."""
    graph = (f"aformat=sample_rates={_PEAK_SAMPLE_RATE}:channel_layouts=mono,"
             f"asetnsamples=n={_PEAK_BLOCK}:p=0,astats=metadata=1:reset=1,"
             f"ametadata=mode=print:key=lavfi.astats.Overall.Peak_level:file=-")
    cmd = [_bin("ffmpeg"), "-v", "error", "-i", path, "-vn", "-af", graph, "-f", "null", "-"]
    try:
        res = _run(cmd)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if res.returncode != 0:
        return []
    peaks = []
    for m in _PEAK_RE.finditer(res.stdout):
        txt = m.group(1)
        try:
            db = float(txt)
        except ValueError:
            db = float("-inf")
        peaks.append(0.0 if db == float("-inf") or db != db else min(1.0, 10 ** (db / 20.0)))
    return [round(p, 3) for p in peaks]


def strip_layout(duration: float) -> Dict[str, float]:
    """Cuántos fotogramas tiene la tira y cada cuántos segundos se toma uno (máx. STRIP_MAX_FRAMES)."""
    duration = max(0.0, float(duration))
    interval = max(0.5, duration / STRIP_MAX_FRAMES) if duration > 0 else 1.0
    count = max(1, min(STRIP_MAX_FRAMES, int(duration / interval) + 1))
    cols = min(STRIP_COLS, count)
    rows = -(-count // cols)
    return {"interval": interval, "count": count, "cols": cols, "rows": rows, "tw": STRIP_TILE_W, "th": STRIP_TILE_H}


def strip_index(layout: Dict[str, float], t: float) -> int:
    """Número de fotograma de la tira (0-based) que representa el tiempo `t` del archivo."""
    idx = int(max(0.0, t) / layout["interval"])
    return max(0, min(int(layout["count"]) - 1, idx))


def extract_strip(path: str, out_jpg: str, duration: float) -> Optional[Dict[str, float]]:
    """Una sola pasada de FFmpeg: una hoja con todos los fotogramas en cuadrícula. Devuelve la disposición o None."""
    lay = strip_layout(duration)
    vf = (f"fps=1/{lay['interval']:.4f},scale={STRIP_TILE_W}:{STRIP_TILE_H}:force_original_aspect_ratio=decrease,"
          f"pad={STRIP_TILE_W}:{STRIP_TILE_H}:(ow-iw)/2:(oh-ih)/2:black,tile={lay['cols']}x{lay['rows']}")
    cmd = [_bin("ffmpeg"), "-y", "-loglevel", "error", "-i", path, "-an", "-vf", vf, "-frames:v", "1",
           "-q:v", "4", out_jpg]
    try:
        _run(cmd, timeout=900)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return lay if os.path.isfile(out_jpg) and os.path.getsize(out_jpg) > 0 else None


class MediaCache:
    def __init__(self, folder: str):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._lock = threading.Lock()
        self._pending: Set[str] = set()
        self._tried: Set[str] = set()
        self._updates: List[str] = []
        self._subs: Dict[int, List[str]] = {}             # suscriptores extra (cada tira de miniaturas tiene el suyo)
        self._next_sub = 1
        self._peaks_mem: Dict[str, List[float]] = {}
        self._thread: Optional[threading.Thread] = None

    # ---- rutas -------------------------------------------------------------

    def _key(self, path: str) -> Optional[str]:
        try:
            st = os.stat(path)
        except OSError:
            return None
        raw = f"{os.path.abspath(path)}|{st.st_mtime_ns}|{st.st_size}"
        return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:20]

    def _file(self, path: str, suffix: str) -> Optional[str]:
        key = self._key(path)
        return os.path.join(self.folder, key + suffix) if key else None

    def thumb_path(self, path: str) -> Optional[str]:
        f = self._file(path, ".png")
        return f if f and os.path.isfile(f) and os.path.getsize(f) > 0 else None

    def strip_path(self, path: str) -> Optional[str]:
        f = self._file(path, ".strip.jpg")
        return f if f and os.path.isfile(f) and os.path.getsize(f) > 0 else None

    def strip_layout(self, path: str) -> Optional[Dict[str, float]]:
        """Disposición de la tira de fotogramas de un archivo (None si todavía no está lista)."""
        if self.strip_path(path) is None:
            return None
        f = self._file(path, ".strip.json")
        try:
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) and "interval" in data else None
        except (OSError, ValueError, TypeError):
            return None

    def peaks(self, path: str) -> Optional[List[float]]:
        f = self._file(path, ".peaks.json")
        if not f:
            return None
        if f in self._peaks_mem:
            return self._peaks_mem[f]
        if os.path.isfile(f):
            try:
                with open(f, encoding="utf-8") as fh:
                    data = json.load(fh)
                self._peaks_mem[f] = data
                return data
            except (OSError, ValueError):
                return None
        return None

    # ---- peticiones ----------------------------------------------------------

    def request(self, path: str) -> None:
        """Pide generar miniatura/picos si faltan. No bloquea."""
        key = self._key(path)
        if key is None:
            return
        low = path.lower()
        wants_thumb = not low.endswith(AUDIO_EXTS)
        wants_peaks = not low.endswith(IMAGE_EXTS)
        wants_strip = wants_thumb and not low.endswith(IMAGE_EXTS)
        have_thumb = (not wants_thumb) or self.thumb_path(path) is not None
        have_peaks = (not wants_peaks) or self.peaks(path) is not None
        have_strip = (not wants_strip) or self.strip_layout(path) is not None
        if have_thumb and have_peaks and have_strip:
            return
        with self._lock:
            if key in self._pending or key in self._tried:
                return
            self._pending.add(key)
        self._queue.put(path)
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._worker, name="media-cache", daemon=True)
            self._thread.start()

    def drain_updates(self) -> List[str]:
        with self._lock:
            out, self._updates = self._updates, []
        return out

    def subscribe(self) -> int:
        """Un suscriptor propio de avisos «archivo listo» (varios widgets pueden escuchar sin quitarse los avisos)."""
        with self._lock:
            token = self._next_sub
            self._next_sub += 1
            self._subs[token] = []
        return token

    def unsubscribe(self, token: int) -> None:
        with self._lock:
            self._subs.pop(token, None)

    def drain_for(self, token: int) -> List[str]:
        with self._lock:
            out = self._subs.get(token, [])
            self._subs[token] = []
        return out

    # ---- hilo de fondo ---------------------------------------------------------

    def _worker(self) -> None:
        while True:
            try:
                path = self._queue.get(timeout=30)
            except queue.Empty:
                return                                   # el hilo se reinicia en la proxima peticion
            key = self._key(path)
            try:
                self._generate(path)
            except Exception:                            # noqa: BLE001 - nunca debe morir el hilo
                logging.exception("No pude generar la vista previa de %s", path)
            finally:
                with self._lock:
                    if key:
                        self._pending.discard(key)
                        self._tried.add(key)
                    self._updates.append(path)
                    for lst in self._subs.values():
                        lst.append(path)

    def _generate(self, path: str) -> None:
        low = path.lower()
        if not low.endswith(AUDIO_EXTS) and self.thumb_path(path) is None:
            out = self._file(path, ".png")
            if out:
                extract_thumbnail(path, out)
        if not low.endswith(AUDIO_EXTS) and not low.endswith(IMAGE_EXTS) and self.strip_layout(path) is None:
            out = self._file(path, ".strip.jpg")
            meta = self._file(path, ".strip.json")
            if out and meta:
                try:
                    duration = _probe_duration(path)
                except Exception:                        # noqa: BLE001
                    duration = 0.0
                layout = extract_strip(path, out, duration) if duration > 0 else None
                if layout:
                    with open(meta, "w", encoding="utf-8") as fh:
                        json.dump(layout, fh)
        if not low.endswith(IMAGE_EXTS) and self.peaks(path) is None:
            out = self._file(path, ".peaks.json")
            if out:
                peaks = extract_peaks(path)
                with open(out, "w", encoding="utf-8") as fh:
                    json.dump(peaks, fh)
                self._peaks_mem[out] = peaks
