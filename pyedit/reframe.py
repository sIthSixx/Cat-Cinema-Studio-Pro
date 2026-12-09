"""
pyedit.reframe - reencuadre automático: la cámara virtual sigue a las personas al pasar a vertical (SIN Qt).

Cuando un video horizontal llena un cuadro vertical solo se ve una franja. Este módulo decide QUÉ franja:

1. **Mira** el tramo a pocos fotogramas por segundo y en tamaño pequeño (barato): caras con YuNet (detector de
   caras abierto, MIT, ~0,2 MB, lo ejecuta el OpenCV que ya trae el programa) y, por si no hay caras, dónde se mueve
   la imagen.
2. **Elige el encuadre** de cada instante: la franja que cubre más «cara», dando más peso a las caras grandes y
   claras (quien está cerca de la cámara) y un poco de continuidad con el instante anterior. Sirve igual para una
   persona sola que para un grupo.
3. **Mueve la cámara como un operador:** se queda quieta mientras la persona se mueve dentro del cuadro; si sale o
   cambia el plano, corta (cambio grande) o se desliza suave (cambio pequeño). Sin temblores.

El resultado son keyframes de posición X (fracción del ancho de la secuencia, 0 = centrado) por clip. Aplicarlos
al proyecto está en `Controller.apply_reframe`.
"""
from __future__ import annotations

import logging
import os
import subprocess
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple

from . import budget
from .core import NO_WINDOW, EditorError, _bin

try:
    import numpy as np
except Exception:                                      # noqa: BLE001
    np = None                                          # type: ignore[assignment]
try:
    import cv2
except Exception:                                      # noqa: BLE001
    cv2 = None                                         # type: ignore[assignment]

log = logging.getLogger(__name__)

FACE_DIR, FACE_FILE = "face", "yunet.onnx"
CREDITS = (
    ("YuNet (detección de caras), Shiqi Yu — OpenCV Zoo", "MIT License",
     "https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet"),
)

FPS = 4.0                       # fotogramas analizados por segundo
WORK_W = 480                    # ancho al que se analiza
MIN_FACE = 0.02                 # caras más pequeñas (fracción del ancho) no cuentan: público lejano
MEDIAN = 5                      # filtro de mediana sobre los objetivos (muestras)
HOLD = 0.22                     # la cámara no se mueve mientras el objetivo esté a menos de esto (× ancho visible)
CUT = 0.55                      # cambios mayores que esto (× ancho visible) son un corte, no un paneo
EASE = 0.6                      # duración del paneo suave (s)
MIN_SHOT = 1.5                  # un encuadre dura al menos esto (s)
# Ritmo de la cámara virtual: (HOLD, CUT, EASE, MIN_SHOT). «normal» son los valores de arriba.
PACES = {"calm": (0.30, 0.65, 0.9, 2.5), "normal": (HOLD, CUT, EASE, MIN_SHOT), "lively": (0.15, 0.45, 0.4, 0.9)}
PACE_NAMES = (("calm", "Tranquila"), ("normal", "Normal"), ("lively", "Ágil"))


def _pace(name: str) -> Tuple[float, float, float, float]:
    return PACES.get(name, PACES["normal"])

Progress = Callable[[float, str], bool]


@dataclass
class Sample:
    t: float                                          # segundos del archivo
    faces: List[Tuple[float, float, float, float]] = field(default_factory=list)   # (cx, ancho, alto, confianza) 0..1
    motion: Optional["np.ndarray"] = None             # movimiento por columnas (0..1), suma 1


# --------------------------------------------------------------------------
# Modelo
# --------------------------------------------------------------------------

def model_path() -> Optional[str]:
    from . import catai
    for folder in catai._candidates():
        p = os.path.join(folder, FACE_DIR, FACE_FILE)
        if os.path.isfile(p):
            return p
    return None


def available() -> bool:
    return np is not None and cv2 is not None and hasattr(cv2, "FaceDetectorYN") and model_path() is not None


def _detector(w: int, h: int):
    path = model_path()
    if path is None or cv2 is None or not hasattr(cv2, "FaceDetectorYN"):
        return None
    try:
        return cv2.FaceDetectorYN.create(path, "", (w, h), 0.6, 0.3, 50)
    except Exception:                                  # noqa: BLE001 - sin caras: queda el movimiento
        log.exception("No pude cargar el detector de caras")
        return None


# --------------------------------------------------------------------------
# 1. Mirar
# --------------------------------------------------------------------------

def sample(path: str, start: float, end: float, src_w: int, src_h: int,
           progress: Optional[Progress] = None) -> List[Sample]:
    """Caras y movimiento del tramo start..end del archivo, FPS veces por segundo."""
    if np is None:
        raise EditorError("Falta numpy para el reencuadre.")
    w = WORK_W if src_w >= WORK_W else max(16, src_w // 2 * 2)
    h = max(16, int(round(w * src_h / max(src_w, 1) / 2)) * 2)
    cmd = [_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", str(budget.current().analysis_threads),
           "-ss", f"{max(0.0, start):.3f}", "-t", f"{max(0.1, end - start):.3f}", "-i", path, "-an",
           "-vf", f"fps={FPS:g},scale={w}:{h}:flags=area", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    det = _detector(w, h)
    size = w * h * 3
    total = max(1, int((end - start) * FPS))
    out: List[Sample] = []
    prev = None
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **NO_WINDOW)
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            img = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            s = Sample(start + len(out) / FPS)
            if det is not None:
                _, faces = det.detect(img)
                for f in (faces if faces is not None else []):
                    x, y, fw, fh, conf = float(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[-1])
                    if fw / w >= MIN_FACE:
                        s.faces.append(((x + fw / 2) / w, fw / w, fh / h, conf))
            gray = img.mean(axis=2)
            if prev is not None:
                cols = np.abs(gray - prev).mean(axis=0)
                cols = np.maximum(cols - np.median(cols), 0.0)
                if cols.sum() > 1e-6:
                    s.motion = (cols / cols.sum()).astype(np.float32)
            prev = gray
            out.append(s)
            if progress and len(out) % 8 == 0 and progress(min(1.0, len(out) / total), "Buscando caras…") is False:
                raise EditorError("Cancelado.")
    except BaseException:
        proc.kill()
        raise
    finally:
        proc.stdout.close()
        proc.wait()
    return out


# --------------------------------------------------------------------------
# 2. Elegir el encuadre
# --------------------------------------------------------------------------

def _coverage(lo: "np.ndarray", hi: "np.ndarray", a: float, b: float) -> "np.ndarray":
    """Qué parte de [a, b] cubre cada franja [lo, hi] (0..1)."""
    return np.clip((np.minimum(hi, b) - np.maximum(lo, a)) / max(b - a, 1e-6), 0.0, 1.0)


def targets(samples: Sequence[Sample], visible: float) -> List[Optional[float]]:
    """Centro (0..1 del ancho del archivo) del mejor encuadre en cada muestra; None si no hay nada que seguir."""
    half = visible / 2
    xs = np.linspace(half, 1 - half, 121) if visible < 1 else np.array([0.5])
    lo, hi = xs - half, xs + half
    out: List[Optional[float]] = []
    last: Optional[float] = None
    for s in samples:
        score = np.zeros_like(xs)
        weight = 0.0
        for cx, fw, fh, conf in s.faces:
            wgt = (fw * fh) ** 0.75 * conf
            score += wgt * _coverage(lo, hi, cx - fw / 2, cx + fw / 2)
            score += 0.3 * wgt * np.clip(1 - np.abs(xs - cx) / half, 0.0, 1.0)     # mejor centrada que al borde
            weight += wgt
        if weight <= 0 and s.motion is not None:          # sin caras: donde hay movimiento (pesa poco)
            n = len(s.motion)
            edges = np.linspace(0, 1, n + 1)
            centers = (edges[:-1] + edges[1:]) / 2
            inside = (centers[None, :] >= lo[:, None]) & (centers[None, :] <= hi[:, None])
            score = (inside * s.motion[None, :]).sum(axis=1)
            mid = float((centers * s.motion).sum())                         # centro del movimiento
            score = score + 0.3 * np.clip(1 - np.abs(xs - mid) / half, 0.0, 1.0) * float(score.max())
            weight = 0.3 if score.max() - score.min() > 0.15 else 0.0
        if weight <= 0:
            out.append(None)
            continue
        if last is not None:                               # continuidad: no saltar entre empates
            score = score - 0.15 * weight * np.abs(xs - last)
        best = float(xs[int(np.argmax(score))])
        out.append(best)
        last = best
    return out


def _fill_gaps(vals: Sequence[Optional[float]]) -> List[float]:
    known = [v for v in vals if v is not None]
    if not known:
        return [0.5] * len(vals)
    out, cur = [], known[0]
    for v in vals:
        cur = cur if v is None else v
        out.append(cur)
    return out


# --------------------------------------------------------------------------
# 3. La cámara
# --------------------------------------------------------------------------

@dataclass
class Shot:
    start: float                 # segundos desde el inicio del tramo
    x: float                     # centro del encuadre (0..1 del ancho del archivo)


def shots(times: Sequence[float], vals: Sequence[float], visible: float, pace: str = "normal") -> List[Shot]:
    """Encuadres fijos: uno nuevo solo cuando el objetivo se aleja de verdad y durante un rato."""
    hold, _cut, _ease, min_shot = _pace(pace)
    if not vals:
        return [Shot(0.0, 0.5)]
    v = np.asarray(vals, np.float32)
    if len(v) >= MEDIAN:
        pad = MEDIAN // 2
        vp = np.pad(v, pad, mode="edge")
        v = np.array([np.median(vp[i:i + MEDIAN]) for i in range(len(v))], np.float32)
    tol = hold * visible
    out = [Shot(float(times[0]), float(v[0]))]
    away_since: Optional[int] = None
    for i in range(1, len(v)):
        if abs(v[i] - out[-1].x) <= tol:
            away_since = None
            continue
        if away_since is None:
            away_since = i
        if times[i] - times[away_since] >= 0.5:               # se fue y no vuelve: nuevo encuadre
            seg = v[away_since:i + 1]
            out.append(Shot(float(times[away_since]), float(np.median(seg))))
            away_since = None
    merged: List[Shot] = []                                    # sin encuadres de menos de MIN_SHOT
    for k, s in enumerate(out):
        nxt = out[k + 1].start if k + 1 < len(out) else float(times[-1]) + 1 / FPS
        if nxt - s.start < min_shot and (merged or k + 1 < len(out)):
            continue                                          # también el primero: lo cubre el siguiente
        if merged and abs(s.x - merged[-1].x) <= tol:
            continue
        merged.append(s)
    for k, s in enumerate(merged):                            # cada encuadre: la mediana de lo que abarca
        nxt = merged[k + 1].start if k + 1 < len(merged) else float(times[-1]) + 1
        idx = [i for i, t in enumerate(times) if s.start <= t < nxt]
        if idx:
            s.x = float(np.median(v[idx]))
    merged[0].start = 0.0
    return merged


def keyframes(shots_: Sequence[Shot], visible: float, duration: float,
              pace: str = "normal") -> List[Tuple[float, float, str]]:
    """(tiempo del tramo, centro 0..1, interpolación). Cortes = «hold»; cambios pequeños = paneo suave."""
    _hold, cut, ease, _min = _pace(pace)
    if not shots_:
        return [(0.0, 0.5, "hold")]
    keys: List[Tuple[float, float, str]] = [(0.0, shots_[0].x, "hold")]
    for prev, s in zip(shots_, shots_[1:]):
        if abs(s.x - prev.x) > cut * visible:
            keys.append((s.start, s.x, "hold"))
        else:
            a = max(keys[-1][0] + 0.05, s.start - ease / 2)
            b = min(duration, s.start + ease / 2)
            if b - a < 0.1:
                keys.append((s.start, s.x, "hold"))
                continue
            keys.append((a, prev.x, "bezier"))
            keys.append((b, s.x, "hold"))
    return [(round(t, 3), round(x, 4), i) for t, x, i in keys if t <= duration + 1e-6]


def follow(path: str, start: float, end: float, src_w: int, src_h: int, visible: float,
           progress: Optional[Progress] = None, pace: str = "normal") -> Tuple[List[Tuple[float, float, str]], dict]:
    """Todo junto para un tramo del archivo. Devuelve (keyframes, resumen)."""
    if visible >= 0.999:
        return [(0.0, 0.5, "hold")], {"faces": 0, "shots": 1}
    smp = sample(path, start, end, src_w, src_h, progress)
    tv = targets(smp, visible)
    vals = _fill_gaps(tv)
    times = [s.t - start for s in smp]
    sh = shots(times, vals, visible, pace)
    with_faces = sum(1 for s in smp if s.faces)
    return keyframes(sh, visible, end - start, pace), {"faces": with_faces, "samples": len(smp), "shots": len(sh)}
