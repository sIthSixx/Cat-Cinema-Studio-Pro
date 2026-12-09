"""
pyedit.scratch - Scratching Cat: rotoscopia automática con seguimiento de movimiento (SIN Qt).

Cómo se usa (lo hace la interfaz):
  1. Sobre un fotograma se pintan trazos: «añadir» sobre lo que se quiere aislar y «quitar» sobre lo que no.
  2. Se analiza hacia delante, hacia atrás o en ambos sentidos. Cada trazo sigue el movimiento de la imagen que lo
     rodea (flujo óptico) y en cada fotograma se recalcula la máscara (GrabCut) a partir de:
       - los trazos ya desplazados (seguro dentro / seguro fuera),
       - la máscara del fotograma anterior deformada con el flujo óptico (probablemente dentro),
       - una franja alrededor (probablemente fuera) y el resto (fuera).
     Después se limpian manchas sueltas y se mezcla con la anterior para que el borde no tiemble (consistencia).
  3. Si algo se escapa, se pintan más trazos en ese fotograma y se vuelve a analizar desde ahí.

Todo se calcula a una resolución reducida (no exige a la máquina) y se guarda como fotogramas PNG en una carpeta de
trabajo; `assemble` los junta en un solo video en gris (FFV1, sin pérdida) que el render usa como máscara de alfa.
La máscara está ligada al tiempo del ARCHIVO (no de la secuencia): recortar o mover el clip no la estropea.
"""
from __future__ import annotations

import json
import math
import os
import threading
import subprocess
from dataclasses import asdict, dataclass, field
from typing import Callable, Iterator, List, Optional, Sequence, Tuple

from .core import NO_WINDOW, EditorError, _bin, probe

try:                                                   # OpenCV y numpy van dentro del programa compilado
    import cv2
    import numpy as np
except Exception:                                      # noqa: BLE001
    cv2 = None                                         # type: ignore[assignment]
    np = None                                          # type: ignore[assignment]

QUALITY_WIDTH = {"fast": 480, "high": 854}
MATTE_MAX_WIDTH = 1920                                  # el borde final se ajusta a esta resolución como máximo
QUALITY_NAMES = (("fast", "Rápida"), ("high", "Alta"))
MANIFEST = "scratch.json"
MATTE = "matte.mkv"


def available() -> bool:
    return cv2 is not None and np is not None


@dataclass
class Stroke:
    frame: int                                         # fotograma del archivo donde se pintó
    kind: str                                          # "add" | "sub"
    points: List[Tuple[float, float]]                  # coordenadas 0..1 del fotograma
    radius: float = 0.012                              # grosor, como fracción del ancho


@dataclass
class Job:
    """Estado guardado en la carpeta de trabajo (scratch.json)."""
    path: str
    fps: float
    width: int                                         # tamaño del análisis (forma y seguimiento)
    height: int
    strokes: List[Stroke] = field(default_factory=list)
    done: List[int] = field(default_factory=list)      # fotogramas ya analizados
    consistency: float = 0.5
    quality: str = "fast"
    matte_width: int = 0                               # tamaño de la máscara final (bordes ajustados a la imagen)
    matte_height: int = 0

    def save(self, folder: str) -> None:
        data = asdict(self)
        tmp = os.path.join(folder, MANIFEST + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, os.path.join(folder, MANIFEST))

    @staticmethod
    def load(folder: str) -> Optional["Job"]:
        try:
            with open(os.path.join(folder, MANIFEST), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return None
        strokes = [Stroke(int(s["frame"]), s["kind"], [tuple(p) for p in s["points"]], float(s.get("radius", 0.012)))
                   for s in data.get("strokes", [])]
        return Job(data["path"], float(data["fps"]), int(data["width"]), int(data["height"]), strokes,
                   sorted(set(int(i) for i in data.get("done", []))), float(data.get("consistency", 0.5)),
                   data.get("quality", "fast"), int(data.get("matte_width") or data["width"]),
                   int(data.get("matte_height") or data["height"]))


def new_job(path: str, quality: str = "fast") -> Job:
    info = probe(path)
    if not info.has_video or info.width <= 0:
        raise EditorError("Scratching Cat necesita un clip con imagen.")
    qw = QUALITY_WIDTH.get(quality, 480)
    k = min(1.0, qw / info.width, math.sqrt(qw * qw * 9 / 16 / (info.width * max(info.height, 1))))
    w = max(2, int(info.width * k) // 2 * 2)                  # por área: un video vertical cuesta lo mismo
    h = max(2, int(round(info.height * w / info.width / 2)) * 2)
    mw = max(w, min(MATTE_MAX_WIDTH, info.width) // 2 * 2)
    mh = max(2, int(round(info.height * mw / info.width / 2)) * 2)
    return Job(os.path.abspath(path), info.fps or 30.0, w, h, quality=quality, matte_width=mw, matte_height=mh)


def frame_file(folder: str, index: int) -> str:
    return os.path.join(folder, f"f{index:06d}.png")


def clip_range(src_in: float, src_out: float, fps: float) -> Tuple[int, int]:
    """Primer y último fotograma del archivo que muestra un clip: lo que Scratching Cat analiza de ese clip."""
    first = int(math.floor(src_in * fps + 1e-6))
    return first, max(first, int(math.ceil(src_out * fps - 1e-6)) - 1)


def coverage(job: Job, first: int, last: int) -> int:
    """Cuántos fotogramas de `first`..`last` tienen ya su máscara (en el resto el clip se ve entero)."""
    return sum(1 for i in job.done if first <= i <= last)


# --------------------------------------------------------------------------
# Lectura de fotogramas
# --------------------------------------------------------------------------

def read_frames(job: Job, first: int, last: int, full: bool = False) -> Iterator[Tuple[int, "np.ndarray"]]:
    """Fotogramas first..last (incluidos) del archivo en BGR: al tamaño del análisis o, con full, al de la máscara."""
    if last < first:
        return
    t0 = first / job.fps
    count = last - first + 1
    w, h = (job.matte_width, job.matte_height) if full else (job.width, job.height)
    cmd = [_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{t0:.4f}", "-i", job.path,
           "-frames:v", str(count), "-vf", f"fps={job.fps:.6f},scale={w}:{h}:flags=area",
           "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    size = w * h * 3
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **NO_WINDOW)
    try:
        index = first
        while index <= last:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield index, np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            index += 1
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()


def read_frames_reverse(job: Job, first: int, last: int, full: bool = False,
                        chunk: int = 24) -> Iterator[Tuple[int, "np.ndarray"]]:
    """Igual que read_frames pero de last a first, por tandas (la memoria no crece con la duración del clip)."""
    end = last
    while end >= first:
        start = max(first, end - chunk + 1)
        block = list(read_frames(job, start, end, full))
        if not block:
            break
        for item in reversed(block):
            yield item
        end = start - 1


# --------------------------------------------------------------------------
# Borde fino: filtro guiado (la máscara se ajusta a los bordes reales de la imagen a resolución completa)
# --------------------------------------------------------------------------

def refine_edges(full_bgr: "np.ndarray", coarse: "np.ndarray", radius: int = 0, eps: float = 2e-4,
                 contrast: float = 1.0) -> "np.ndarray":
    """
    Filtro guiado rápido (He et al.): la máscara aproximada (resolución del análisis) se lleva al tamaño completo
    siguiendo los bordes de la imagen. Deja un alfa suave en pelo y bordes finos en vez de una escalera.
    """
    H, W = full_bgr.shape[:2]
    h, w = coarse.shape[:2]
    guide_full = cv2.cvtColor(full_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    guide = cv2.resize(guide_full, (w, h), interpolation=cv2.INTER_AREA)
    p = coarse.astype(np.float32) / 255.0
    r = radius or max(2, int(round(w / 160)))
    box = (2 * r + 1, 2 * r + 1)
    mean_i = cv2.boxFilter(guide, -1, box)
    mean_p = cv2.boxFilter(p, -1, box)
    var_i = cv2.boxFilter(guide * guide, -1, box) - mean_i * mean_i
    cov = cv2.boxFilter(guide * p, -1, box) - mean_i * mean_p
    a = cov / (var_i + eps)
    b = mean_p - a * mean_i
    mean_a = cv2.resize(cv2.boxFilter(a, -1, box), (W, H), interpolation=cv2.INTER_LINEAR)
    mean_b = cv2.resize(cv2.boxFilter(b, -1, box), (W, H), interpolation=cv2.INTER_LINEAR)
    q = mean_a * guide_full + mean_b
    # lejos del borde la máscara es segura: solo la franja del borde queda suave
    hard = cv2.resize(coarse, (W, H), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
    k = max(3, int(round(W / max(w, 1) * r * 2)) | 1)
    band = cv2.dilate((np.abs(hard - 0.5) < 0.49).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    if contrast != 1.0:                                # borde más firme: sin halo en zonas lisas, pelo aún suave
        q = (q - 0.5) * contrast + 0.5
    out = np.where(band > 0, q, np.round(hard))
    return np.clip(out * 255.0 + 0.5, 0, 255).astype(np.uint8)


# --------------------------------------------------------------------------
# Segmentación de un fotograma
# --------------------------------------------------------------------------

def _draw_strokes(shape: Tuple[int, int], strokes: Sequence[Stroke], kind: str) -> "np.ndarray":
    h, w = shape
    out = np.zeros((h, w), np.uint8)
    for s in strokes:
        if s.kind != kind or not s.points:
            continue
        r = max(1, int(round(s.radius * w)))
        pts = np.array([[int(round(x * (w - 1))), int(round(y * (h - 1)))] for x, y in s.points], np.int32)
        if len(pts) == 1:
            cv2.circle(out, tuple(int(v) for v in pts[0]), r, 255, -1)
        else:
            cv2.polylines(out, [pts], False, 255, thickness=2 * r, lineType=cv2.LINE_8)
    return out


class ColorModel:
    """
    Colores del sujeto (histograma 16x16x16 suavizado) aprendidos del fotograma donde se pintó. Lo que entra nuevo en
    la máscara o queda en una zona tapada tiene que tener colores del sujeto: una mano o un objeto distinto que pasa
    por delante no se cuela aunque el flujo óptico lo arrastre. Se actualiza despacio con las zonas seguras (luz).
    """
    MIN_SHARE = 4e-4                                   # por debajo, ese color casi no aparece en el sujeto

    def __init__(self, frame: "np.ndarray", mask: "np.ndarray"):
        self.hist = self._hist(frame, mask > 127)

    @staticmethod
    def _index(frame):
        q = (frame >> 4).astype(np.int32)
        return (q[..., 0] << 8) | (q[..., 1] << 4) | q[..., 2]

    def _hist(self, frame, sel):
        h = np.bincount(self._index(frame)[sel].ravel(), minlength=4096).astype(np.float32).reshape(16, 16, 16)
        s = np.zeros_like(h)                           # cada color presta a sus vecinos (luz y compresión)
        p = np.pad(h, 1)
        for dz in range(3):
            for dy in range(3):
                for dx in range(3):
                    s += p[dz:dz + 16, dy:dy + 16, dx:dx + 16]
        return (s / max(1.0, float(s.sum()))).ravel()

    def update(self, frame: "np.ndarray", sel: "np.ndarray", rate: float = 0.1) -> None:
        if sel.sum() > 50:
            self.hist = (1 - rate) * self.hist + rate * self._hist(frame, sel)

    def fits(self, frame: "np.ndarray") -> "np.ndarray":
        return self.hist[self._index(frame)] >= self.MIN_SHARE


def _keep_touching(mask: "np.ndarray", seeds: "np.ndarray", prior: Optional["np.ndarray"]) -> "np.ndarray":
    """Quita manchas sueltas: solo quedan las zonas que tocan un trazo de añadir o que ya estaban en la máscara."""
    n, labels = cv2.connectedComponents(mask)
    if n <= 2:
        return mask
    keep = np.zeros(n, bool)
    keep[np.unique(labels[seeds > 0])] = True
    if prior is not None:
        overlap = np.bincount(labels[prior > 127].ravel(), minlength=n)
        sizes = np.bincount(labels.ravel(), minlength=n)
        keep |= overlap > 0.35 * np.maximum(sizes, 1)
    keep[0] = False
    return np.where(keep[labels], 255, 0).astype(np.uint8)


def segment(frame: "np.ndarray", strokes: Sequence[Stroke], prior: Optional["np.ndarray"] = None,
            consistency: float = 0.5, reliable: Optional["np.ndarray"] = None,
            colors: Optional[ColorModel] = None) -> "np.ndarray":
    """
    Máscara (0..255) de un fotograma. `prior`: la del fotograma vecino ya deformada (None en el primero).
    `reliable`: dónde la imagen coincide con la del vecino deformada; donde no (algo tapó o destapó esa zona, como
    una mano que pasa por delante) la máscara anterior no se da por segura y decide el color.
    """
    h, w = frame.shape[:2]
    add = _draw_strokes((h, w), strokes, "add")
    sub = _draw_strokes((h, w), strokes, "sub")
    gc = np.full((h, w), cv2.GC_BGD, np.uint8)
    unit = max(3, int(round(0.03 * w)))
    if prior is not None and prior.max() > 127:
        inside = (prior > 127).astype(np.uint8)
        band = cv2.dilate(inside, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (4 * unit + 1, 4 * unit + 1)))
        core = cv2.erode(inside, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * unit + 1, 2 * unit + 1)))
        gc[band > 0] = cv2.GC_PR_BGD
        gc[inside > 0] = cv2.GC_PR_FGD
        if consistency >= 0.35:
            gc[(core > 0) & (reliable > 0 if reliable is not None else True)] = cv2.GC_FGD
        iters = 2
    else:
        if not add.any():
            return np.zeros((h, w), np.uint8)
        ys, xs = np.nonzero(add)
        bw, bh = xs.max() - xs.min() + 1, ys.max() - ys.min() + 1
        grow_x, grow_y = max(int(bw * 0.9), 4 * unit), max(int(bh * 0.9), 4 * unit)
        x0, x1 = max(0, xs.min() - grow_x), min(w, xs.max() + grow_x + 1)
        y0, y1 = max(0, ys.min() - grow_y), min(h, ys.max() + grow_y + 1)
        gc[y0:y1, x0:x1] = cv2.GC_PR_BGD
        near = cv2.dilate(add, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (6 * unit + 1, 6 * unit + 1)))
        gc[(near > 0) & (gc == cv2.GC_PR_BGD)] = cv2.GC_PR_FGD
        iters = 5
    gc[add > 0] = cv2.GC_FGD
    gc[sub > 0] = cv2.GC_BGD
    if not ((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD)).any():
        return np.zeros((h, w), np.uint8)
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    ys, xs = np.nonzero(gc != cv2.GC_BGD)                 # solo la zona del sujeto (+ fondo alrededor para el color)
    m = 4 * unit
    y0, y1 = max(0, ys.min() - m), min(h, ys.max() + m + 1)
    x0, x1 = max(0, xs.min() - m), min(w, xs.max() + m + 1)
    sub_gc = np.ascontiguousarray(gc[y0:y1, x0:x1])
    try:
        cv2.setRNGSeed(0x5C47)          # GrabCut arranca al azar: misma semilla = misma máscara (en cualquier hilo)
        cv2.grabCut(np.ascontiguousarray(frame[y0:y1, x0:x1]), sub_gc, None, bgd, fgd, iters, cv2.GC_INIT_WITH_MASK)
        gc[y0:y1, x0:x1] = sub_gc
    except cv2.error:
        pass
    mask = np.where((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    if colors is not None and prior is not None:
        doubtful = (prior <= 127) | (reliable == 0 if reliable is not None else False)
        mask[doubtful & (mask > 0) & ~colors.fits(frame) & (add == 0)] = 0
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k)
    mask = _keep_touching(mask, add, prior)
    if prior is not None and consistency > 0:          # el borde no tiembla de un fotograma a otro
        a = min(max(consistency, 0.0), 1.0) * 0.6
        mask = cv2.addWeighted(mask, 1.0 - a, prior, a, 0)
        mask = np.where(mask > 127, 255, 0).astype(np.uint8)
    return mask


# --------------------------------------------------------------------------
# Seguimiento entre fotogramas
# --------------------------------------------------------------------------

def _gray(frame):
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)


OCCLUSION_DIFF = 28                                    # diferencia de color (0..255) que delata algo que tapa


def warp_with_check(mask: "np.ndarray", g_from: "np.ndarray", g_to: "np.ndarray", frame_from: "np.ndarray",
                    frame_to: "np.ndarray") -> Tuple["np.ndarray", "np.ndarray"]:
    """
    Lleva la máscara del fotograma `from` al `to` con flujo óptico denso y dice dónde fiarse de ella: se deforma
    también la imagen anterior y donde no se parece a la actual hubo una oclusión (o el flujo falló).
    """
    flow = cv2.calcOpticalFlowFarneback(g_to, g_from, None, 0.5, 3, 21, 3, 5, 1.2, 0)
    h, w = mask.shape
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    mx, my = gx + flow[..., 0], gy + flow[..., 1]
    warped = cv2.remap(mask, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    seen = cv2.remap(frame_from, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    diff = cv2.absdiff(seen, frame_to).max(axis=2)
    diff = cv2.blur(diff, (5, 5))
    bad = (diff > OCCLUSION_DIFF).astype(np.uint8)
    unit = max(3, int(round(0.015 * w)))
    bad = cv2.dilate(bad, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * unit + 1, 2 * unit + 1)))
    return warped, (bad == 0).astype(np.uint8)


def warp_mask(mask: "np.ndarray", g_from: "np.ndarray", g_to: "np.ndarray") -> "np.ndarray":
    """Lleva la máscara del fotograma `from` al `to` con flujo óptico denso."""
    flow = cv2.calcOpticalFlowFarneback(g_to, g_from, None, 0.5, 3, 21, 3, 5, 1.2, 0)
    h, w = mask.shape
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    return cv2.remap(mask, gx + flow[..., 0], gy + flow[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)


def track_strokes(strokes: Sequence[Stroke], g_from: "np.ndarray", g_to: "np.ndarray", frame_to: int,
                  reliable: Optional["np.ndarray"] = None) -> List[Stroke]:
    """
    Mueve cada trazo con lo que lo rodea (Lucas-Kanade, de ida y de vuelta). Un punto que no vuelve a su sitio, o que
    cae donde algo tapó la imagen (`reliable` = 0), deja de contar: así un trazo nunca se va pegado a una mano que
    pasa por delante del sujeto.
    """
    h, w = g_from.shape
    out: List[Stroke] = []
    for s in strokes:
        if not s.points:
            continue
        pts = np.array([[x * (w - 1), y * (h - 1)] for x, y in s.points], np.float32).reshape(-1, 1, 2)
        nxt, st, _err = cv2.calcOpticalFlowPyrLK(g_from, g_to, pts, None, winSize=(21, 21), maxLevel=3)
        if nxt is None:
            continue
        back, st2, _err2 = cv2.calcOpticalFlowPyrLK(g_to, g_from, nxt, None, winSize=(21, 21), maxLevel=3)
        fb = np.linalg.norm((pts - back).reshape(-1, 2), axis=1)
        ok = (st.reshape(-1) == 1) & (st2.reshape(-1) == 1) & (fb < 1.0)
        moved = nxt.reshape(-1, 2)
        inside = ok & (moved[:, 0] >= 0) & (moved[:, 0] <= w - 1) & (moved[:, 1] >= 0) & (moved[:, 1] <= h - 1)
        if reliable is not None and inside.any():
            ix = np.clip(np.round(moved[:, 0]).astype(int), 0, w - 1)
            iy = np.clip(np.round(moved[:, 1]).astype(int), 0, h - 1)
            inside &= reliable[iy, ix] > 0
        if not inside.any():
            continue                                   # el trazo salió de cuadro o quedó tapado
        points = [(float(x / (w - 1)), float(y / (h - 1))) for x, y in moved[inside]]
        out.append(Stroke(frame_to, s.kind, points, s.radius))
    return out


# --------------------------------------------------------------------------
# Análisis
# --------------------------------------------------------------------------

Progress = Callable[[int, int], bool]                   # (hechos, total) -> False para cancelar


def analyze(folder: str, job: Job, start: int, first: int, last: int, direction: str = "forward",
            progress: Optional[Progress] = None) -> int:
    """
    Analiza desde el fotograma `start` (donde hay trazos) hacia delante hasta `last`, hacia atrás hasta `first`, o
    en ambos sentidos. Devuelve cuántos fotogramas quedaron hechos. Guarda cada máscara como PNG en `folder`.
    """
    if not available():
        raise EditorError("Scratching Cat necesita OpenCV (opencv-python) y numpy.")
    os.makedirs(folder, exist_ok=True)
    seeds = [s for s in job.strokes if s.frame == start]
    if not any(s.kind == "add" for s in seeds):
        raise EditorError("Pinta al menos un trazo de «añadir» sobre lo que quieres aislar en este fotograma.")
    runs: List[Tuple[int, int, int]] = []
    if direction in ("forward", "both"):
        runs.append((start, last, 1))
    if direction in ("backward", "both"):
        runs.append((start, first, -1))
    total = sum(abs(b - a) + 1 for a, b, _ in runs)
    done = set(job.done)
    refine = (job.matte_width, job.matte_height) != (job.width, job.height)
    lock = threading.Lock()
    state = {"count": 0, "stop": False}

    def tick(index: int) -> bool:
        """Un fotograma más; False si hay que parar (cancelado)."""
        with lock:
            done.add(index)
            state["count"] += 1
            if state["stop"]:
                return False
            if progress is not None and progress(state["count"], total) is False:
                state["stop"] = True
                return False
        return True

    def run(a: int, b: int, step: int, write_start: bool) -> None:
        lo, hi = min(a, b), max(a, b)
        frames = (read_frames(job, lo, hi, full=refine) if step > 0
                  else read_frames_reverse(job, lo, hi, full=refine))     # hacia atrás: por tandas, sin llenar la RAM
        strokes = list(seeds)
        prev_gray = prev_mask = prev_frame = None
        colors: Optional[ColorModel] = None
        for index, big in frames:
            frame = cv2.resize(big, (job.width, job.height), interpolation=cv2.INTER_AREA) if refine else big
            gray = _gray(frame)
            # trazos pintados a mano en este fotograma (correcciones) mandan sobre los que vienen siguiendo
            own = [s for s in job.strokes if s.frame == index]
            if prev_gray is not None:
                prior, reliable = warp_with_check(prev_mask, prev_gray, gray, prev_frame, frame)
                strokes = track_strokes(strokes, prev_gray, gray, index, reliable)
                if own and index != start:
                    strokes = strokes + own                # correcciones pintadas aquí: se suman y siguen
            else:
                prior = reliable = None
            if own and index == start:
                strokes = own
            mask = segment(frame, strokes, prior, job.consistency, reliable, colors)
            if colors is None:
                colors = ColorModel(frame, mask) if mask.any() else None
            elif reliable is not None:
                colors.update(frame, (mask > 127) & (reliable > 0))
            if index != start or write_start:          # el de partida lo escribe un solo tramo
                cv2.imwrite(frame_file(folder, index), refine_edges(big, mask) if refine and mask.any() else
                            (cv2.resize(mask, (job.matte_width, job.matte_height),
                                        interpolation=cv2.INTER_LINEAR) if refine else mask))
            prev_gray, prev_mask, prev_frame = gray, mask, frame
            if not tick(index):
                return

    from .budget import current
    if len(runs) == 2 and current().analysis_threads >= 2:
        # hacia delante y hacia atrás no dependen uno del otro (los dos parten de los trazos): uno en cada núcleo
        # (OpenCV suelta el GIL en GrabCut y el flujo óptico). En equipos ligeros, uno detrás de otro.
        errors: List[BaseException] = []

        def guarded(*args) -> None:
            try:
                run(*args)
            except BaseException as exc:                # noqa: BLE001 - se relanza en el hilo principal
                errors.append(exc)
                state["stop"] = True

        back = threading.Thread(target=guarded, args=(*runs[1], False), daemon=True, name="scratch-atras")
        back.start()
        guarded(*runs[0], True)
        back.join()
        if errors:
            raise errors[0]
    else:
        for n, (a, b, step) in enumerate(runs):
            run(a, b, step, n == 0)
            if state["stop"]:
                break
    job.done = sorted(done)
    job.save(folder)
    return state["count"]


def assemble(folder: str, job: Job) -> Tuple[str, float]:
    """Junta las máscaras en un video gris sin pérdida. Devuelve (ruta, segundo del archivo donde empieza)."""
    if not job.done:
        raise EditorError("Todavía no hay fotogramas analizados.")
    first, last = min(job.done), max(job.done)
    white = None
    for i in range(first, last + 1):                   # huecos sin analizar: se ve la imagen completa
        if not os.path.exists(frame_file(folder, i)):
            if white is None:
                white = np.full((job.matte_height or job.height, job.matte_width or job.width), 255, np.uint8)
            cv2.imwrite(frame_file(folder, i), white)
    out = os.path.join(folder, MATTE)
    tmp = os.path.join(folder, "matte_tmp.mkv")
    cmd = [_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-framerate", f"{job.fps:.6f}", "-start_number", str(first), "-i", os.path.join(folder, "f%06d.png"),
           "-frames:v", str(last - first + 1), "-c:v", "ffv1", "-pix_fmt", "gray", tmp]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **NO_WINDOW)
    if res.returncode != 0 or not os.path.exists(tmp):
        raise EditorError("No pude guardar la máscara: " + (res.stderr or "").strip()[-300:])
    os.replace(tmp, out)
    return out, first / job.fps


def clear_from(folder: str, job: Job, index: int, direction: str) -> None:
    """Olvida las máscaras desde `index` en ese sentido (antes de volver a analizar con trazos nuevos)."""
    keep = [i for i in job.done if (i < index if direction == "forward" else i > index)] if direction != "all" else []
    for i in set(job.done) - set(keep):
        try:
            os.remove(frame_file(folder, i))
        except OSError:
            pass
    job.done = sorted(keep)


def mask_at(folder: str, index: int) -> Optional["np.ndarray"]:
    path = frame_file(folder, index)
    if not available() or not os.path.exists(path):
        return None
    return cv2.imread(path, cv2.IMREAD_GRAYSCALE)
