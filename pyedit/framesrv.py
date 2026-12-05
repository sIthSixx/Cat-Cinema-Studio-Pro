"""Servidor de fotogramas (SIN Qt): compone la secuencia con FFmpeg y guarda los fotogramas listos.

Diseño tomado del servidor de fotogramas de FilmCraft, escrito a nuestra manera:

* los fotogramas se piden por número y se guardan en una caché con presupuesto de bytes (se descarta lo que hace más tiempo
  que no se usa); lo que ya está calculado no se vuelve a calcular;
* mientras llega el fotograma exacto se enseña el más cercano que ya se tiene (`nearest`), así que al arrastrar el cabezal
  no hay destellos en negro ni se bloquea la interfaz;
* al reproducir, un proceso FFmpeg compone la secuencia por delante del cabezal («prefetch») y se detiene solo cuando va
  `lead` fotogramas adelantado (contrapresión: si nadie lee, FFmpeg se bloquea en la tubería);
* en pausa, un cabezal nuevo lanza una ráfaga corta (pocos fotogramas) para que avanzar paso a paso sea inmediato.

Es la MISMA composición que la exportación (`build_render_command`), así lo que se ve es lo que se exporta.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from .core import NO_WINDOW, EditorError
from .project import Project, build_render_command

PREROLL_FRAMES = 6            # al reproducir, el reloj arranca cuando hay estos fotogramas listos...
PREROLL_TIMEOUT_S = 1.5       # ...o pasado este tiempo (arrancar FFmpeg tarda más que decodificar en proceso)
DEFAULT_LEAD = 24             # fotogramas que la reproducción mantiene por delante del cabezal
BURST_FRAMES = 6              # fotogramas de una ráfaga en pausa
DEFAULT_BUDGET = 256 << 20    # bytes de caché de fotogramas


@dataclass(frozen=True)
class Frame:
    w: int
    h: int
    data: bytes               # rgb24, w*h*3 bytes


def preview_scale(project_width: int, target_width: int) -> float:
    """Escala (≤ 1) para que el fotograma de vista previa tenga ~target_width de ancho (ancho par, mínimo 160)."""
    if project_width <= 0:
        return 1.0
    target = max(160, min(int(target_width), project_width))
    return min(1.0, target / project_width)


def frame_size(project: Project, scale: float) -> Tuple[int, int]:
    """Tamaño que FFmpeg le dará a la salida (misma regla de redondeo que build_render_command)."""
    return max(2, int(project.width * scale) // 2 * 2), max(2, int(project.height * scale) // 2 * 2)


class FrameStore:
    """Caché LRU de fotogramas por número, con presupuesto de bytes. Segura entre hilos."""

    def __init__(self, budget: int = DEFAULT_BUDGET):
        self.budget = max(1 << 20, int(budget))
        self._data: "OrderedDict[int, Frame]" = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self._bytes = 0

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def usage(self) -> Tuple[int, int]:
        with self._lock:
            return self._bytes, self.budget

    def put(self, n: int, frame: Frame) -> None:
        with self._lock:
            old = self._data.pop(n, None)
            if old is not None:
                self._bytes -= len(old.data)
            self._data[n] = frame
            self._bytes += len(frame.data)
            while self._bytes > self.budget and len(self._data) > 1:
                _k, f = self._data.popitem(last=False)
                self._bytes -= len(f.data)

    def get(self, n: int) -> Optional[Frame]:
        with self._lock:
            f = self._data.get(n)
            if f is not None:
                self._data.move_to_end(n)
            return f

    def has(self, n: int) -> bool:
        with self._lock:
            return n in self._data

    def nearest(self, n: int, max_distance: int) -> Optional[Tuple[int, Frame]]:
        """El fotograma ya calculado más cercano a n (a `max_distance` o menos). Los empates los gana el anterior."""
        with self._lock:
            best: Optional[int] = None
            for k in self._data:
                d = abs(k - n)
                if d <= max_distance and (best is None or d < abs(best - n) or (d == abs(best - n) and k < best)):
                    best = k
            return (best, self._data[best]) if best is not None else None

    def ready_run(self, start: int, limit: int) -> int:
        """Cuántos fotogramas seguidos desde `start` ya están (hasta `limit`)."""
        with self._lock:
            n = 0
            while n < limit and (start + n) in self._data:
                n += 1
            return n


class _Job:
    """Un proceso FFmpeg que compone un tramo de la secuencia y va entregando fotogramas."""

    def __init__(self, server: "FrameServer", project: Project, start: int, count: Optional[int], scale: float,
                 revision: int, stream: bool):
        self.server = server
        self.start = start
        self.count = count                    # None = hasta el final de la secuencia
        self.scale = scale
        self.revision = revision
        self.stream = stream                  # True: reproducción (respeta la contrapresión); False: ráfaga
        self.project = project
        self.proc: Optional[subprocess.Popen] = None
        self.stop_flag = False
        self.done = False
        self.error = ""
        self.next_frame = start               # el siguiente fotograma que llegará
        self.last_stderr = ""
        self.thread = threading.Thread(target=self._run, name="frames-job", daemon=True)

    def begin(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_flag = True
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    def _run(self) -> None:
        fps = max(1.0, self.project.fps)
        a = self.start / fps
        end_t = self.project.duration
        if self.count is not None:
            end_t = min(end_t, (self.start + self.count) / fps)
        if end_t - a <= 1.0 / (2 * fps):
            self.done = True
            return
        w, h = frame_size(self.project, self.scale)
        size = w * h * 3
        workdir = tempfile.mkdtemp(prefix="pyedit_fs_")
        try:
            try:
                cmd, _total = build_render_command(self.project, "pipe:1", workdir, scale=self.scale,
                                                   in_out=(a, end_t), stream="video")
            except EditorError as exc:
                if "vacía" not in str(exc):
                    raise
                # tramo sin ningún clip (un hueco): lo que se ve es negro, no un error
                last = int(end_t * fps + 0.5)
                black = Frame(w, h, bytes(size))
                for n in range(self.start, min(last, self.start + 900)):
                    if self.revision == self.server.revision:
                        self.server.store.put(n, black)
                self.next_frame = max(self.next_frame, min(last, self.start + 900))
                self.server._notify()
                return
            self.proc = subprocess.Popen(cmd, cwd=workdir, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **NO_WINDOW)
            err_buf: List[bytes] = []
            threading.Thread(target=self._drain_err, args=(self.proc, err_buf), daemon=True).start()
            stdout = self.proc.stdout
            while not self.stop_flag:
                data = _read_exact(stdout, size)
                if len(data) < size:
                    break
                if self.stop_flag:
                    break
                n = self.next_frame
                self.next_frame += 1
                if self.revision == self.server.revision:
                    self.server.store.put(n, Frame(w, h, data))
                    self.server._notify()
                if self.stream:
                    while (not self.stop_flag and self.next_frame - self.server.playhead > self.server.lead
                           and self.revision == self.server.revision):
                        time.sleep(0.01)
            if not self.stop_flag:
                self.proc.wait(timeout=5)
                if self.proc.returncode not in (0, None) and self.next_frame == self.start:
                    self.error = b"".join(err_buf).decode("utf-8", "replace")[-400:] or f"ffmpeg salió con {self.proc.returncode}"
        except Exception as exc:                      # noqa: BLE001 - nunca dejar morir el hilo en silencio
            self.error = str(exc)
        finally:
            self.stop()
            proc = self.proc
            if proc is not None:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                for f in (proc.stdout, proc.stderr):
                    try:
                        if f is not None:
                            f.close()
                    except OSError:
                        pass
            self.done = True
            shutil.rmtree(workdir, ignore_errors=True)
            if self.error:
                self.server._job_failed(self)

    @staticmethod
    def _drain_err(proc: subprocess.Popen, buf: List[bytes]) -> None:
        try:
            for line in proc.stderr:
                buf.append(line)
                if len(buf) > 40:
                    buf.pop(0)
        except Exception:                             # noqa: BLE001
            pass


def _read_exact(stream, size: int) -> bytes:
    chunks: List[bytes] = []
    got = 0
    while got < size:
        chunk = stream.read(size - got)
        if not chunk:
            break
        chunks.append(chunk)
        got += len(chunk)
    return chunks[0] if len(chunks) == 1 else b"".join(chunks)


class FrameServer:
    """Pide, calcula y guarda fotogramas. `notify` se llama (desde un hilo de trabajo) cuando llega uno nuevo."""

    def __init__(self, notify: Optional[Callable[[], None]] = None, budget: int = DEFAULT_BUDGET,
                 on_error: Optional[Callable[[str], None]] = None):
        self.store = FrameStore(budget)
        self._notify_cb = notify
        self._error_cb = on_error
        self.project: Optional[Project] = None
        self.scale = 1.0
        self.revision = 0
        self.playhead = 0               # fotograma que se está mirando (para la contrapresión)
        self.lead = DEFAULT_LEAD
        self._stream: Optional[_Job] = None
        self._bursts: List[_Job] = []
        self._lock = threading.RLock()
        self.failures = 0
        self.stats: Dict[str, int] = {"jobs": 0, "bursts": 0, "streams": 0}

    # ---- configuración -------------------------------------------------------------------------------

    def configure(self, project: Project, scale: float, revision: int) -> bool:
        """Cambia lo que se compone. Si el contenido, la escala o la revisión cambian, la caché ya no vale."""
        with self._lock:
            scale = max(0.05, min(1.0, float(scale)))
            changed = revision != self.revision or abs(scale - self.scale) > 1e-6 or self.project is None
            if changed:
                self._stop_jobs()
                self.store.clear()
            self.project, self.scale, self.revision = project, scale, revision
            return changed

    def shutdown(self) -> None:
        with self._lock:
            self._stop_jobs()

    def _stop_jobs(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream = None
        for j in self._bursts:
            j.stop()
        self._bursts = []

    def _notify(self) -> None:
        if self._notify_cb is not None:
            try:
                self._notify_cb()
            except Exception:                         # noqa: BLE001
                pass

    def _job_failed(self, job: _Job) -> None:
        if job.stop_flag and not job.error:
            return
        self.failures += 1
        if self._error_cb is not None and job.error:
            try:
                self._error_cb(job.error)
            except Exception:                         # noqa: BLE001
                pass

    # ---- lectura -------------------------------------------------------------------------------------

    def get(self, n: int) -> Optional[Frame]:
        return self.store.get(n)

    def nearest(self, n: int, max_distance: int = 120) -> Optional[Tuple[int, Frame]]:
        return self.store.nearest(n, max_distance)

    def set_playhead(self, n: int) -> None:
        self.playhead = int(n)

    # ---- peticiones ----------------------------------------------------------------------------------

    def request(self, n: int, burst: int = BURST_FRAMES) -> None:
        """Pide el fotograma n (en pausa o al arrastrar). Si no está, lanza una ráfaga corta que empieza en él."""
        with self._lock:
            if self.project is None or self.store.has(n):
                return
            self.playhead = int(n)
            st = self._stream
            if st is not None and not st.done and st.start <= n < st.next_frame + self.lead + 2 and n >= st.next_frame - 1:
                return                                # la reproducción ya viene hacia ese fotograma
            for j in self._bursts[:]:                 # la ráfaga pendiente que ya no se mira se descarta
                if j.done:
                    self._bursts.remove(j)
                elif not (j.start <= n < j.start + (j.count or 1)):
                    j.stop()
                    self._bursts.remove(j)
                else:
                    return                            # una ráfaga viva ya cubre n
            job = _Job(self, self.project, max(0, int(n)), max(1, int(burst)), self.scale, self.revision, stream=False)
            self._bursts.append(job)
            self.stats["bursts"] += 1
            self.stats["jobs"] += 1
            job.begin()

    def start_stream(self, n: int, lead: int = DEFAULT_LEAD) -> None:
        """Reproducción: compone desde el fotograma n hasta el final, por delante del cabezal."""
        with self._lock:
            if self.project is None:
                return
            self.lead = max(4, int(lead))
            self.playhead = int(n)
            if self._stream is not None:
                self._stream.stop()
            # lo que ya está en caché no se vuelve a pedir: la corriente arranca después del tramo ya listo
            ready = self.store.ready_run(int(n), 10_000)
            self._stream = _Job(self, self.project, int(n) + ready, None, self.scale, self.revision, stream=True)
            self.stats["streams"] += 1
            self.stats["jobs"] += 1
            self._stream.begin()

    def stop_stream(self) -> None:
        with self._lock:
            if self._stream is not None:
                self._stream.stop()
                self._stream = None

    def stream_alive(self) -> bool:
        st = self._stream
        return st is not None and not st.done

    def stream_start(self) -> int:
        """Primer fotograma que pidió la corriente en marcha (para detectar un salto atrás del cabezal)."""
        st = self._stream
        return st.start if st is not None else self.playhead

    def stream_end(self) -> int:
        """Siguiente fotograma que traerá la corriente (para saber cuánto tiene de ventaja)."""
        st = self._stream
        return st.next_frame if st is not None else self.playhead

    def ready_ahead(self, n: int, limit: int = 1000) -> int:
        return self.store.ready_run(int(n), limit)
