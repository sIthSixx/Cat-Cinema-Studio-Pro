"""Canalización de la mejora (SIN Qt): decodificar → limpiar → reescalar → posprocesar → codificar con el audio.

Es el equivalente del «RenderJob» de la herramienta rescaladora, pero genérico: recibe cualquier video (en el editor
es el intermedio que genera el render de la secuencia) y un «enhancer» intercambiable (IA o clásico).

Tres hilos: uno lee fotogramas del decodificador de FFmpeg (tubería de bytes BGR), el principal los procesa y otro
los escribe en el codificador de FFmpeg. Colas pequeñas mantienen la memoria acotada.
"""
from __future__ import annotations

import logging
import os
import queue
import subprocess
import threading
import time
from collections import deque
from typing import Callable, Deque, Dict, List, Optional, Sequence

from ..core import EditorError, NO_WINDOW, _bin
from ..project import RenderCancelled
from . import post as _post
from .config import POWER_PAUSE, EnhancePlan, EnhanceSettings

THERMAL_RESUME_DELTA = 7          # se reanuda cuando la GPU baja a (límite − 7 °C)


def color_info(height: int) -> Dict[str, str]:
    """Matriz y etiquetas de color: BT.709 para HD y superior, BT.601 para definición estándar."""
    if height >= 720:
        return {"matrix": "bt709", "tags": ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]}
    return {"matrix": "bt601", "tags": ["-colorspace", "smpte170m", "-color_primaries", "smpte170m",
                                        "-color_trc", "smpte170m"]}


def decoder_command(src: str, extra_input: Optional[Sequence[str]] = None) -> List[str]:
    return [_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", *(extra_input or []),
            "-i", src, "-map", "0:v:0", "-an", "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1"]


def encoder_command(src: str, out: str, w: int, h: int, fps: float, video_args: Sequence[str],
                    container: Sequence[str], with_audio: bool) -> List[str]:
    info = color_info(h)
    cmd = [_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-nostdin",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", f"{fps:.5f}", "-i", "pipe:0"]
    if with_audio:
        cmd += ["-i", src]
    cmd += ["-map", "0:v:0"]
    if with_audio:
        cmd += ["-map", "1:a:0?"]
    cmd += ["-vf", f"scale=out_color_matrix={info['matrix']}:out_range=tv,format=yuv420p",
            *video_args, *info["tags"]]
    if with_audio:
        cmd += ["-c:a", "copy"]
    cmd += [*container, out]
    return cmd


def wait_if_hot(gpu_stats: Optional[Callable[[], Optional[dict]]], limit: int, status: Callable[[str], None],
                should_cancel: Callable[[], bool], sleep: Callable[[float], None] = time.sleep,
                poll: float = 2.0) -> bool:
    """Si la GPU pasa del límite, pausa hasta que baje (límite − 7 °C). Devuelve True si hubo pausa."""
    if gpu_stats is None:
        return False
    st = gpu_stats()
    temp = st.get("temp") if st else None
    if temp is None or temp < limit:
        return False
    resume = limit - THERMAL_RESUME_DELTA
    status(f"GPU a {temp:.0f} °C (límite {limit} °C): pausa para enfriar hasta {resume} °C…")
    while True:
        sleep(poll)
        if should_cancel():
            return True
        st = gpu_stats()
        temp = st.get("temp") if st else None
        if temp is None or temp <= resume:
            break
        status(f"GPU a {temp:.0f} °C: enfriando hasta {resume} °C…")
    status("GPU enfriada: se reanuda la mejora.")
    return True


def _drain(stream, sink: Deque[str]) -> None:
    try:
        for raw in stream:
            line = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else str(raw).strip()
            if line:
                sink.append(line)
    except Exception:                                   # noqa: BLE001
        pass


def run_pipeline(src: str, out: str, *, in_w: int, in_h: int, fps: float, total_frames: int,
                 settings: EnhanceSettings, plan: EnhancePlan, enhancer,
                 video_args: Sequence[str], container: Sequence[str] = (), with_audio: bool = True,
                 decode_input_args: Optional[Sequence[str]] = None,
                 on_progress: Optional[Callable[[float], None]] = None,
                 on_stats: Optional[Callable[[Dict], None]] = None,
                 on_status: Optional[Callable[[str], None]] = None,
                 should_cancel: Optional[Callable[[], bool]] = None,
                 gpu_stats: Optional[Callable[[], Optional[dict]]] = None,
                 sleep: Callable[[float], None] = time.sleep) -> str:
    """Procesa `src` y escribe `out`. Lanza RenderCancelled o EditorError (con el texto de FFmpeg) si algo falla."""
    import numpy as np                                   # solo aquí: sin numpy el editor sigue funcionando

    status = on_status or (lambda text: None)
    cancelled = should_cancel or (lambda: False)
    out_w, out_h = plan.out_w, plan.out_h
    frame_bytes = in_w * in_h * 3
    total_frames = max(1, int(total_frames))

    status(f"Preparando el motor ({'IA' if settings.engine == 'ai' else 'clásico'})…")
    key = enhancer.ensure(settings.profile, plan.scale)
    postproc = _post.make_post(out_w, out_h, settings.quality_dict())
    pause_factor = POWER_PAUSE.get(settings.power, 0.0)

    dec = subprocess.Popen(decoder_command(src, decode_input_args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           **NO_WINDOW)
    enc = subprocess.Popen(encoder_command(src, out, out_w, out_h, fps, video_args, container, with_audio),
                           stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **NO_WINDOW)
    dec_err: Deque[str] = deque(maxlen=20)
    enc_err: Deque[str] = deque(maxlen=20)
    drains = []
    for proc, sink in ((dec, dec_err), (enc, enc_err)):
        t = threading.Thread(target=_drain, args=(proc.stderr, sink), daemon=True)
        t.start()
        drains.append(t)

    q_in: "queue.Queue" = queue.Queue(maxsize=6)
    q_out: "queue.Queue" = queue.Queue(maxsize=6)
    stop = threading.Event()
    writer_failed = threading.Event()

    def reader() -> None:
        try:
            while not stop.is_set():
                buf = dec.stdout.read(frame_bytes)
                if not buf or len(buf) < frame_bytes:
                    break
                while not stop.is_set():
                    try:
                        q_in.put(buf, timeout=0.2)
                        break
                    except queue.Full:
                        continue
        finally:
            while not stop.is_set():
                try:
                    q_in.put(None, timeout=0.2)
                    break
                except queue.Full:
                    continue

    def writer() -> None:
        try:
            while True:
                try:
                    item = q_out.get(timeout=0.2)
                except queue.Empty:
                    if stop.is_set():
                        return
                    continue
                if item is None:
                    return
                enc.stdin.write(item)
        except (BrokenPipeError, OSError, ValueError):
            writer_failed.set()

    t_read = threading.Thread(target=reader, daemon=True)
    t_write = threading.Thread(target=writer, daemon=True)
    t_read.start()
    t_write.start()

    done = 0
    t0 = time.time()
    last_stat = 0.0
    error: Optional[str] = None
    was_cancelled = False
    try:
        while True:
            if cancelled():
                was_cancelled = True
                break
            if writer_failed.is_set():
                error = "El codificador se detuvo antes de terminar."
                break
            try:
                buf = q_in.get(timeout=0.2)
            except queue.Empty:
                continue
            if buf is None:
                break
            frame_t0 = time.time()
            if wait_if_hot(gpu_stats, settings.temp_limit, status, cancelled, sleep):
                if cancelled():
                    was_cancelled = True
                    break
            frame = np.frombuffer(buf, dtype=np.uint8).reshape(in_h, in_w, 3).copy()
            frame = _post.denoise_frame(frame, settings.denoise)
            upscaled = enhancer.enhance(frame, out_w, out_h)
            result = postproc.apply(upscaled, frame) if postproc is not None else upscaled
            data = np.ascontiguousarray(result).tobytes()
            while True:
                try:
                    q_out.put(data, timeout=0.2)
                    break
                except queue.Full:
                    if cancelled() or writer_failed.is_set():
                        break
            done += 1
            if pause_factor > 0:
                sleep((time.time() - frame_t0) * pause_factor)
            now = time.time()
            if on_progress:
                on_progress(min(done / total_frames, 1.0))
            if on_stats and now - last_stat >= 0.5:
                last_stat = now
                speed = done / max(now - t0, 1e-6)
                on_stats({"done": done, "total": total_frames, "fps": speed,
                          "eta": max(total_frames - done, 0) / max(speed, 1e-6), "engine": key})
    except RuntimeError as exc:
        error = str(exc)
    finally:
        stop.set()
        if not was_cancelled and error is None:
            try:
                q_out.put(None, timeout=5)
            except queue.Full:
                pass
        t_read.join(timeout=3)
        if was_cancelled or error is not None:
            for proc in (dec, enc):
                try:
                    proc.kill()
                except OSError:
                    pass
        else:
            t_write.join(timeout=30)
        try:
            enc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            dec.stdout.close()
        except OSError:
            pass
        for proc in (dec, enc):
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
        for t in drains:
            t.join(timeout=3)
        for proc in (dec, enc):
            try:
                proc.stderr.close()
            except (OSError, ValueError):
                pass

    if was_cancelled:
        _remove(out)
        raise RenderCancelled("Exportación cancelada.")
    if error is not None:
        _remove(out)
        details = "\n".join(enc_err) if writer_failed.is_set() else ""
        raise EditorError(error + (("\n" + details) if details else ""))
    if done == 0:
        _remove(out)
        raise EditorError("No se pudo leer ningún fotograma del video intermedio.\n" + "\n".join(dec_err))
    if enc.returncode != 0:
        _remove(out)
        raise EditorError("El codificador falló:\n" + "\n".join(enc_err))
    logging.info("Mejora terminada: %d fotogramas en %.1f s", done, time.time() - t0)
    if on_progress:
        on_progress(1.0)
    return out


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
