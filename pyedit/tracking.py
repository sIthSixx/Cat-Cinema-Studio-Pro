"""
pyedit.tracking - seguimiento de movimiento de un objeto (SIN Qt).

Se marca un recuadro alrededor del objeto en un fotograma y se sigue hacia delante y/o hacia atrás:
  1. Puntos con textura dentro del recuadro (esquinas de Shi-Tomasi).
  2. Flujo óptico de Lucas-Kanade de ida y de vuelta: solo cuentan los puntos que regresan a menos de medio píxel
     de donde salieron (los que patinan, se tapan o cambian de objeto se descartan).
  3. Con los buenos se estima desplazamiento + escala (+ giro) con RANSAC.
  4. Se afina la posición con correlación de una plantilla del objeto y el pico se interpola por debajo del píxel.
El resultado son posiciones en coordenadas 0..1 del fotograma (independientes de la resolución) que la interfaz
convierte en keyframes de Posición (para que un título o una imagen sigan al objeto) o en su inverso (estabilizar).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from .core import EditorError, probe
from .scratch import Job, available, cv2, np, read_frames, read_frames_reverse

TRACK_WIDTH = 1280                                     # resolución de trabajo máxima (precisión subpíxel sobre ella)


@dataclass
class Sample:
    cx: float                                          # centro, 0..1 del fotograma
    cy: float
    scale: float = 1.0                                 # respecto al fotograma inicial
    angle: float = 0.0                                 # grados, sentido horario
    confidence: float = 1.0


def _job(path: str) -> Job:
    info = probe(path)
    if not info.has_video or info.width <= 0:
        raise EditorError("El seguimiento necesita un clip con imagen.")
    w = min(TRACK_WIDTH, info.width) // 2 * 2
    h = max(2, int(round(info.height * w / info.width / 2)) * 2)
    return Job(path, info.fps or 30.0, w, h, matte_width=w, matte_height=h)


def _subpixel_peak(res: "np.ndarray", loc: Tuple[int, int]) -> Tuple[float, float]:
    """Interpola el máximo de la correlación con una parábola en cada eje."""
    x, y = loc

    def fit(a: float, b: float, c: float) -> float:
        d = a - 2 * b + c
        return 0.0 if abs(d) < 1e-9 else 0.5 * (a - c) / d

    dx = fit(res[y, x - 1], res[y, x], res[y, x + 1]) if 0 < x < res.shape[1] - 1 else 0.0
    dy = fit(res[y - 1, x], res[y, x], res[y + 1, x]) if 0 < y < res.shape[0] - 1 else 0.0
    return x + max(-0.5, min(0.5, dx)), y + max(-0.5, min(0.5, dy))


class Tracker:
    """Sigue UN objeto fotograma a fotograma. Coordenadas internas en píxeles del tamaño de trabajo."""

    def __init__(self, gray: "np.ndarray", box: Tuple[float, float, float, float]):
        h, w = gray.shape
        cx, cy, bw, bh = box
        self.size = (w, h)
        self.cx, self.cy = cx * w, cy * h
        self.bw, self.bh = max(8.0, bw * w), max(8.0, bh * h)
        self.scale, self.angle = 1.0, 0.0
        self.vx = self.vy = 0.0
        self.prev = gray
        self.tsize = (max(8, int(round(self.bw))), max(8, int(round(self.bh))))
        self.template = self._patch(gray)                   # recorte subpíxel exacto, centrado en el recuadro
        self.anchor = self.template                        # la del primer fotograma: evita que el error se acumule
        self.points = self._features(gray)

    def _rect(self, cx, cy, s):
        w, h = self.size
        bw, bh = self.bw * s, self.bh * s
        x0, y0 = int(max(0, cx - bw / 2)), int(max(0, cy - bh / 2))
        x1, y1 = int(min(w, cx + bw / 2)), int(min(h, cy + bh / 2))
        return x0, y0, x1, y1

    def _patch(self, gray):
        """El objeto en su marco original (sin el giro ni la escala actuales), centrado con precisión subpíxel."""
        tw, th = self.tsize
        m = cv2.getRotationMatrix2D((tw / 2.0, th / 2.0), -self.angle, self.scale)
        m[0, 2] += self.cx - tw / 2.0
        m[1, 2] += self.cy - th / 2.0
        return cv2.warpAffine(gray, m, (tw, th), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                              borderMode=cv2.BORDER_REPLICATE)

    def _features(self, gray):
        x0, y0, x1, y1 = self._rect(self.cx, self.cy, self.scale)
        mask = np.zeros_like(gray)
        mask[y0:y1, x0:x1] = 255
        pts = cv2.goodFeaturesToTrack(gray, maxCorners=120, qualityLevel=0.01, minDistance=4, mask=mask, blockSize=5)
        if pts is not None and len(pts):
            cv2.cornerSubPix(gray, pts, (5, 5), (-1, -1),
                             (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_COUNT, 30, 0.01))
        return pts

    def _match(self, gray, px, py, pad, tpl=None):
        """Correlación de la plantilla alrededor de (px, py): (cx, cy, puntuación) con precisión subpíxel."""
        w, h = self.size
        tpl = self.template if tpl is None else tpl
        if tpl is None:
            return None
        if abs(self.scale - 1.0) > 0.02 or abs(self.angle) > 1.5:   # la plantilla gira y escala con el objeto
            th0, tw0 = tpl.shape
            m = cv2.getRotationMatrix2D((tw0 / 2.0, th0 / 2.0), -self.angle, self.scale)
            tw1, th1 = max(4, int(tw0 * self.scale)), max(4, int(th0 * self.scale))
            m[0, 2] += (tw1 - tw0) / 2.0
            m[1, 2] += (th1 - th0) / 2.0
            tpl = cv2.warpAffine(tpl, m, (tw1, th1), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        th, tw = tpl.shape
        x0, y0 = int(max(0, px - tw / 2 - pad)), int(max(0, py - th / 2 - pad))
        x1, y1 = int(min(w, px + tw / 2 + pad)), int(min(h, py + th / 2 + pad))
        area = gray[y0:y1, x0:x1]
        if area.shape[0] <= th or area.shape[1] <= tw:
            return None
        res = cv2.matchTemplate(area, tpl, cv2.TM_CCOEFF_NORMED)
        _mn, mx, _l, loc = cv2.minMaxLoc(res)
        sx, sy = _subpixel_peak(res, loc)
        return x0 + sx + tw / 2.0, y0 + sy + th / 2.0, float(mx)

    def _flow(self, gray):
        """Movimiento de los puntos con ida y vuelta: (centro nuevo, escala, giro, confianza) o None."""
        if self.points is None or len(self.points) < 4:
            return None
        lk = dict(winSize=(21, 21), maxLevel=4, criteria=(cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_COUNT, 30, 0.01))
        nxt, st, _ = cv2.calcOpticalFlowPyrLK(self.prev, gray, self.points, None, **lk)
        back, st2, _ = cv2.calcOpticalFlowPyrLK(gray, self.prev, nxt, None, **lk)
        fb = np.linalg.norm((self.points - back).reshape(-1, 2), axis=1)
        good = (st.reshape(-1) == 1) & (st2.reshape(-1) == 1) & (fb < 0.5)
        if good.sum() < 4:
            return None
        m, inl = cv2.estimateAffinePartial2D(self.points[good], nxt[good], method=cv2.RANSAC, ransacReprojThreshold=1.0)
        if m is None:
            return None
        c = m @ np.array([self.cx, self.cy, 1.0])
        return (float(c[0]), float(c[1]), math.hypot(m[0, 0], m[1, 0]),
                math.degrees(math.atan2(m[1, 0], m[0, 0])), float(inl.sum()) / max(1, int(good.sum())))

    def step(self, gray: "np.ndarray") -> Sample:
        w, h = self.size
        old = (self.cx, self.cy)
        px, py = self.cx + self.vx, self.cy + self.vy              # predicción: misma velocidad que antes
        size = max(self.bw, self.bh) * self.scale
        found = self._match(gray, px, py, max(12.0, 0.6 * size))
        if self.anchor is not None and self.anchor is not self.template:
            fixed = self._match(gray, px, py, max(12.0, 0.6 * size), self.anchor)
            if fixed is not None and (found is None or fixed[2] >= found[2] - 0.06):
                found = fixed                               # la original manda mientras se parezca
        if found is None or found[2] < 0.5:                        # movimiento brusco: se busca más lejos
            wider = self._match(gray, px, py, max(24.0, 1.5 * size))
            if wider is not None and (found is None or wider[2] > found[2]):
                found = wider
        flow = self._flow(gray)
        conf = 0.0
        if found is not None and found[2] >= 0.5:
            self.cx, self.cy, conf = found
            if flow is not None and flow[4] > 0.8 and math.hypot(flow[0] - found[0], flow[1] - found[1]) < 1.0:
                if 0.8 < flow[2] < 1.25:
                    self.scale *= flow[2]
                    self.angle += flow[3]
        elif flow is not None:                                      # la plantilla no sirve (tapado, giro): flujo
            self.cx, self.cy = flow[0], flow[1]
            self.scale *= flow[2]
            self.angle += flow[3]
            conf = 0.5 * flow[4]
        self.vx, self.vy = self.cx - old[0], self.cy - old[1]
        self.prev = gray
        self.points = self._features(gray)
        if conf > 0.9:                                              # la plantilla se renueva despacio
            self.template = cv2.addWeighted(self.template, 0.8, self._patch(gray), 0.2, 0)
        return Sample(self.cx / w, self.cy / h, self.scale, self.angle, conf)


Progress = Callable[[int, int], bool]


def track(path: str, start: int, first: int, last: int, box: Tuple[float, float, float, float],
          direction: str = "both", progress: Optional[Progress] = None) -> Dict[int, Sample]:
    """Sigue el recuadro `box` (cx, cy, ancho, alto en 0..1) marcado en el fotograma `start` del archivo."""
    if not available():
        raise EditorError("El seguimiento necesita OpenCV (opencv-python) y numpy.")
    job = _job(path)
    out: Dict[int, Sample] = {}
    runs: List[Tuple[int, int]] = []
    if direction in ("forward", "both"):
        runs.append((start, last))
    if direction in ("backward", "both"):
        runs.append((start, first))
    total = sum(abs(b - a) + 1 for a, b in runs)
    done = 0
    for a, b in runs:
        frames = read_frames(job, a, b) if b >= a else read_frames_reverse(job, b, a)
        tracker = None
        for index, frame in frames:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if tracker is None:
                tracker = Tracker(gray, box)
                out[index] = Sample(box[0], box[1])
            else:
                out[index] = tracker.step(gray)
            done += 1
            if progress is not None and progress(done, total) is False:
                return out
    return out


def _object_mask(logits: "np.ndarray", w: int, h: int, near: Tuple[float, float]) -> Optional["np.ndarray"]:
    """Máscara del objeto (la mancha más cercana a donde estaba) al tamaño de trabajo, o None si no se ve."""
    m = (cv2.resize(logits.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR) > 0).astype(np.uint8)
    n, labels, stats, cents = cv2.connectedComponentsWithStats(m, connectivity=8)
    if n <= 1:
        return None
    x, y = int(min(max(near[0], 0), w - 1)), int(min(max(near[1], 0), h - 1))
    k = labels[y, x]
    if k == 0:                                         # el punto cayó fuera: la mancha más cercana y grande
        d = np.hypot(cents[1:, 0] - near[0], cents[1:, 1] - near[1]) / np.sqrt(stats[1:, cv2.CC_STAT_AREA])
        k = 1 + int(np.argmin(d))
    return (labels == k).astype(np.uint8)


def inside_mask(mask: "np.ndarray", x: float, y: float, grow: int = 5) -> bool:
    h, w = mask.shape
    xi, yi = int(min(max(x, 0), w - 1)), int(min(max(y, 0), h - 1))
    y0, y1, x0, x1 = max(0, yi - grow), min(h, yi + grow + 1), max(0, xi - grow), min(w, xi + grow + 1)
    return bool(mask[y0:y1, x0:x1].any())


def _bbox(mask: "np.ndarray") -> Tuple[float, float, float, float]:
    ys, xs = np.nonzero(mask)
    return float(xs.min()), float(ys.min()), float(xs.max() + 1), float(ys.max() + 1)


def track_ai(path: str, start: int, first: int, last: int, box: Tuple[float, float, float, float],
             direction: str = "both", progress: Optional[Progress] = None, device: str = "auto") -> Dict[int, Sample]:
    """
    Seguimiento con Cat AI: el seguidor clásico (plantilla subpíxel + flujo) da la precisión, y en cada fotograma la
    red dice dónde está de verdad el objeto (su máscara). Si el seguidor se sale del objeto, se aleja demasiado de
    donde debería estar o pierde confianza (cambios de forma, acercamientos de cámara, giros), se vuelve a colocar
    sobre el objeto con la escala que marca la máscara. Si el objeto se tapa del todo, se mantiene y se recupera.
    """
    from . import catai
    if not (available() and catai.available()):
        return track(path, start, first, last, box, direction, progress)
    net = catai.segmenter(device)
    job = _job(path)
    w, h = job.width, job.height
    out: Dict[int, Sample] = {}
    runs: List[Tuple[int, int]] = []
    if direction in ("forward", "both"):
        runs.append((start, last))
    if direction in ("backward", "both"):
        runs.append((start, first))
    total = sum(abs(b - a) + 1 for a, b in runs)
    done = 0
    cx, cy, bw, bh = box
    size = catai.Segmenter.SIZE
    prompt = np.array([[(cx - bw / 2) * size, (cy - bh / 2) * size], [(cx + bw / 2) * size, (cy + bh / 2) * size],
                       [cx * size, cy * size]], np.float32)
    labels = np.array([2, 3, 1], np.int32)                    # recuadro + su centro
    for a, b in runs:
        frames = read_frames(job, a, b) if b >= a else read_frames_reverse(job, b, a)
        tracker = None
        t = net.new_track(last - first + 1)
        rel = area0 = None
        resets = 0
        for index, frame in frames:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            f = net.encode(frame)
            if tracker is None:
                tracker = Tracker(gray, box)
                net.prompt(t, index, f, prompt, labels)
                out[index] = Sample(cx, cy)
            else:
                logits, score = net.track(t, index, f)
                s = tracker.step(gray)
                m = _object_mask(logits, w, h, (tracker.cx, tracker.cy)) if score > 0 else None
                if m is None:                                 # tapado del todo: se mantiene el seguidor clásico
                    out[index] = Sample(s.cx, s.cy, s.scale, s.angle, 0.0)
                elif rel is None:                             # primer fotograma seguido: dónde cae el punto en el objeto
                    x0, y0, x1, y1 = _bbox(m)
                    rel = ((tracker.cx - x0) / max(x1 - x0, 1.0), (tracker.cy - y0) / max(y1 - y0, 1.0))
                    area0 = float(m.sum()) / max(tracker.scale, 1e-6) ** 2
                    out[index] = s
                else:
                    x0, y0, x1, y1 = _bbox(m)
                    ax, ay = x0 + rel[0] * (x1 - x0), y0 + rel[1] * (y1 - y0)
                    scale_m = math.sqrt(float(m.sum()) / max(area0, 1.0))
                    tol = 0.35 * max(tracker.bw, tracker.bh) * max(tracker.scale, 0.2)
                    inside = inside_mask(m, tracker.cx, tracker.cy)
                    far = math.hypot(tracker.cx - ax, tracker.cy - ay) > tol and s.confidence < 0.8
                    if inside and not far and s.confidence >= 0.5:      # el clásico va bien: manda su precisión
                        cur = ((tracker.cx - x0) / max(x1 - x0, 1.0), (tracker.cy - y0) / max(y1 - y0, 1.0))
                        rel = (0.9 * rel[0] + 0.1 * cur[0], 0.9 * rel[1] + 0.1 * cur[1])
                        area0 = 0.9 * area0 + 0.1 * float(m.sum()) / max(tracker.scale, 1e-6) ** 2
                    if not inside or far or s.confidence < 0.5:
                        # se recoloca: la escala la marca la máscara si cambió de verdad, y la posición fina se busca
                        # con la plantilla original alrededor de donde dice la red (si se parece lo bastante)
                        if 0.2 < scale_m < 5.0 and abs(scale_m / max(tracker.scale, 1e-6) - 1.0) > 0.4:
                            tracker.scale = scale_m
                        size = max(tracker.bw, tracker.bh) * tracker.scale
                        found = tracker._match(gray, ax, ay, max(16.0, 0.8 * size), tracker.anchor)
                        if found is not None and found[2] >= 0.75 and inside_mask(m, found[0], found[1]):
                            px, py, conf = found[0], found[1], float(found[2])
                        else:
                            px, py, conf = ax, ay, 0.5
                        tracker.cx, tracker.cy = px, py
                        tracker.vx = tracker.vy = 0.0
                        tracker.points = tracker._features(gray)
                        out[index] = Sample(px / w, py / h, tracker.scale, tracker.angle, conf)
                        resets += 1
                    else:
                        out[index] = s
            done += 1
            if progress is not None and progress(done, total) is False:
                return out
    return out


def simplify(points: List[Tuple[float, float]], tolerance: float) -> List[Tuple[float, float]]:
    """Douglas-Peucker sobre (tiempo, valor): pocos keyframes que pasan a menos de `tolerance` de cada muestra."""
    if len(points) <= 2:
        return list(points)
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        i, j = stack.pop()
        (t0, v0), (t1, v1) = points[i], points[j]
        worst, at = 0.0, -1
        for k in range(i + 1, j):
            t, v = points[k]
            u = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
            err = abs(v - (v0 + u * (v1 - v0)))
            if err > worst:
                worst, at = err, k
        if worst > tolerance and at > 0:
            keep[at] = True
            stack += [(i, at), (at, j)]
    return [p for p, k in zip(points, keep) if k]
