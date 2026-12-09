"""
pyedit.catai - Cat AI: el motor de inteligencia artificial LOCAL de Cat Cinema (SIN Qt, sin internet).

No es un modelo de lenguaje: son redes de visión que corren en la tarjeta gráfica (DirectML, cualquier marca) o en
el procesador. Hoy da servicio a Scratching Cat:

  * Segmentación y seguimiento de objetos con memoria: los trazos de «añadir» y «quitar» se convierten en puntos
    positivos y negativos sobre el fotograma donde se pintaron; la red dibuja el objeto y, fotograma a fotograma,
    lo vuelve a encontrar comparándolo con lo que recuerda de los anteriores (aunque gire, se tape un momento o
    cambie la luz). Un trazo en otro fotograma lo convierte en una corrección que la red también recuerda.
  * El borde final se ajusta a la imagen a resolución completa con el mismo filtro guiado de Scratching Cat.

Adaptativo: usa la GPU si hay una con memoria suficiente y, si no, el procesador con la mitad de los núcleos (el
equipo no se queda sin aire). Los modelos son archivos .onnx en una carpeta (ver `model_dir`); sin ellos, Scratching
Cat sigue funcionando con su motor clásico.

Créditos de los modelos de terceros: ver `CREDITS`.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional, Sequence, Tuple

from .core import EditorError
from . import scratch
from .scratch import Job, Stroke, cv2, np

log = logging.getLogger(__name__)

try:
    import onnxruntime as ort                          # va dentro del programa compilado (onnxruntime-directml)
except Exception:                                      # noqa: BLE001
    ort = None                                         # type: ignore[assignment]

SEGMENTER = "segmenter"                                # carpeta del modelo de segmentación de video
SEG_FILES = ("vision_encoder.onnx", "mask_decoder.onnx", "memory_encoder.onnx", "memory_attention.onnx",
             "pointer_tpos.onnx", "constants.json")
CREDITS = (
    ("Segment Anything 2.1 (Hiera-Tiny), Meta AI — exportación ONNX de video por square-zero-labs",
     "Apache License 2.0", "https://huggingface.co/square-zero-labs/sam2.1-tiny-video-onnx"),
)

EDGE_CONTRAST = 2.0                                     # la red ya da un borde fiable: el filtro solo afina
_model_dir: Optional[str] = None
_extra_dirs: List[str] = []
_lock = threading.Lock()


# --------------------------------------------------------------------------
# Dónde están los modelos y con qué se ejecutan
# --------------------------------------------------------------------------

def set_model_dir(path: Optional[str]) -> None:
    global _model_dir
    _model_dir = path


def add_search_dir(path: str) -> None:
    """Otra carpeta donde buscar los modelos (la de datos del usuario, por ejemplo)."""
    if path and path not in _extra_dirs:
        _extra_dirs.append(path)


def _candidates() -> List[str]:
    if _model_dir:
        return [_model_dir]
    out = []
    env = os.environ.get("CAT_AI_MODELS")
    if env:
        out.append(env)
    import sys
    base = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.dirname(__file__))
    out.append(os.path.join(base, "catai"))                 # junto al programa
    return out + list(_extra_dirs)


def _complete(folder: str) -> bool:
    return all(os.path.isfile(os.path.join(folder, SEGMENTER, f)) for f in SEG_FILES)


def model_dir() -> str:
    """Carpeta de los modelos: la primera candidata que los tiene completos (o la primera, si ninguna)."""
    cands = _candidates()
    return next((c for c in cands if _complete(c)), cands[0])


def installed() -> bool:
    return _complete(model_dir())


def available() -> bool:
    return ort is not None and scratch.available() and installed()


def gpu_available() -> bool:
    return ort is not None and "DmlExecutionProvider" in ort.get_available_providers()


# La GPU hace UN trabajo de Cat AI a la vez. Dos redes en DirectML corriendo a la vez desde hilos distintos (p. ej.
# Scratching Cat aún trabajando y los subtítulos automáticos) tumban el driver de la gráfica y con él el programa.
GPU_LOCK = threading.RLock()


class _GpuSession:
    """Una sesión de ONNX en la GPU: cada ejecución espera su turno (GPU_LOCK). Lo demás pasa tal cual."""

    def __init__(self, session):
        self._s = session

    def run(self, *args, **kwargs):
        with GPU_LOCK:
            return self._s.run(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._s, name)


def _session(path: str, device: str):
    if device == "gpu":
        with GPU_LOCK:                                 # crear la sesión también reserva memoria de la GPU
            return _GpuSession(_make_session(path, device))
    return _make_session(path, device)


def _make_session(path: str, device: str):
    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    if device == "gpu":
        opts.enable_mem_pattern = False                # DirectML lo pide
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        providers = ["DmlExecutionProvider", "CPUExecutionProvider"]
    else:
        from .budget import current
        opts.intra_op_num_threads = current().ai_threads      # la mitad de los núcleos: deja aire al resto del equipo
        providers = ["CPUExecutionProvider"]
    return ort.InferenceSession(path, sess_options=opts, providers=providers)


def pick_device(preference: str = "auto") -> str:
    if preference == "cpu" or not gpu_available():
        return "cpu"
    return "gpu"


# --------------------------------------------------------------------------
# Segmentador de video con memoria
# --------------------------------------------------------------------------

@dataclass
class _Memory:
    frame: int
    tokens: "np.ndarray"                               # [4096, 1, 64]
    pos: "np.ndarray"                                  # [4096, 1, 64]
    pointer: "np.ndarray"                              # [256]


class Track:
    """Lo que la red recuerda de UN objeto: sus fotogramas de referencia (trazos) y los recientes."""

    def __init__(self, total_frames: int, recent: int):
        self.cond: List[_Memory] = []
        self.recent: Deque[_Memory] = deque(maxlen=recent)
        self.total = max(1, total_frames)


class Segmenter:
    """Las cinco redes del segmentador. La memoria de cada objeto va aparte (Track): varios objetos a la vez.

    Si otra aplicación tiene la GPU al 100 % (otro editor exportando, un juego…), DirectML puede volverse más lento
    que el procesador: tras GPU_SLOW_FRAMES fotogramas seguidos de más de GPU_SLOW_S segundos (lo normal son ~0.15 s
    en la GPU y ~1.3 s en el procesador) se cambia al procesador y el trabajo sigue."""

    SIZE = 1024
    GPU_SLOW_S = 2.5
    GPU_SLOW_FRAMES = 2
    RECENT = 6                                         # fotogramas recientes que recuerda
    POINTERS = 16

    def __init__(self, device: str = "auto"):
        if ort is None:
            raise EditorError("Cat AI necesita onnxruntime.")
        if not installed():
            raise EditorError("Faltan los modelos de Cat AI.")
        folder = os.path.join(model_dir(), SEGMENTER)
        with open(os.path.join(folder, "constants.json"), encoding="utf-8") as fh:
            c = json.load(fh)
        self.tpe = np.asarray(c["memory_temporal_positional_encoding"], np.float32)    # [7, 64]
        self.mean = np.asarray(c["image_mean"], np.float32).reshape(1, 1, 3)
        self.std = np.asarray(c["image_std"], np.float32).reshape(1, 1, 3)
        self.blocks = int(c.get("num_maskmem", 7))
        self.device = pick_device(device)
        self._folder = folder
        self._slow = 0
        try:
            self._load()
        except Exception:                              # noqa: BLE001
            if self.device == "cpu":
                raise
            log.warning("Cat AI: la GPU no pudo cargar los modelos; se usa el procesador", exc_info=True)
            self.device = "cpu"
            self._load()

    def _load(self) -> None:
        load = lambda name: _session(os.path.join(self._folder, name), self.device)    # noqa: E731
        self.enc, self.dec = load("vision_encoder.onnx"), load("mask_decoder.onnx")
        self.menc, self.matt = load("memory_encoder.onnx"), load("memory_attention.onnx")
        self.ptpos = load("pointer_tpos.onnx")

    def note_gpu_time(self, seconds: float) -> bool:
        """Cuenta los fotogramas lentos en la GPU; si se acumulan, pasa al procesador. True si cambió."""
        if self.device != "gpu":
            return False
        self._slow = self._slow + 1 if seconds > self.GPU_SLOW_S else 0
        if self._slow < self.GPU_SLOW_FRAMES:
            return False
        log.warning("Cat AI: la GPU va muy lenta (%.1f s por fotograma; otra aplicación la está usando): "
                    "sigo con el procesador", seconds)
        self.device = "cpu"
        self._slow = 0
        self._load()                                   # la memoria de los objetos son arrays: sigue sirviendo
        return True

    def new_track(self, total_frames: int) -> Track:
        return Track(total_frames, self.POINTERS - 1)

    # ---- redes ----

    def encode(self, frame_bgr: "np.ndarray") -> Dict[str, "np.ndarray"]:
        img = cv2.resize(frame_bgr, (self.SIZE, self.SIZE), interpolation=cv2.INTER_LINEAR)
        x = (cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0 - self.mean) / self.std
        x = np.ascontiguousarray(x.transpose(2, 0, 1)[None])
        names = [o.name for o in self.enc.get_outputs()]
        start = time.perf_counter()
        out = dict(zip(names, self.enc.run(None, {"pixel_values": x})))
        self.note_gpu_time(time.perf_counter() - start)
        return out

    def _decode(self, f: Dict[str, "np.ndarray"], feats2: "np.ndarray", points: "np.ndarray",
                labels: "np.ndarray") -> Dict[str, "np.ndarray"]:
        names = [o.name for o in self.dec.get_outputs()]
        out = self.dec.run(None, {"feats0": f["feats0"], "feats1": f["feats1"], "feats2_cond": feats2,
                                  "input_points": points.reshape(1, 1, -1, 2).astype(np.float32),
                                  "input_labels": labels.reshape(1, 1, -1).astype(np.int32)})
        return dict(zip(names, out))

    def _remember(self, frame: int, f, d, binarize: bool) -> _Memory:
        tokens, pos = self.menc.run(None, {"feats2": f["feats2"], "high_res_mask": d["high_res_mask"],
                                           "object_score_logits": d["object_score_logits"].reshape(1, 1),
                                           "binarize": np.array(1.0 if binarize else 0.0, np.float32)})
        return _Memory(frame, tokens, pos, d["object_pointer"].reshape(-1).copy())

    def _conditioned(self, t: Track, frame: int, f) -> "np.ndarray":
        """Atención a la memoria: los rasgos del fotograma actual a la luz de lo que se recuerda del objeto."""
        dist = lambda m: abs(frame - m.frame)                                          # noqa: E731
        conds = sorted(t.cond, key=dist)[: max(1, self.blocks - self.RECENT)]
        recent = sorted([m for m in t.recent if 0 < dist(m) <= self.RECENT], key=dist)
        tokens, pos = [], []
        for m in conds:
            tokens.append(m.tokens)
            pos.append(m.pos + self.tpe[self.blocks - 1])
        for m in recent[: self.blocks - len(conds)]:
            tokens.append(m.tokens)
            pos.append(m.pos + self.tpe[dist(m) - 1])
        while len(tokens) < self.blocks:                                               # relleno: el más reciente
            tokens.append(tokens[-1])
            pos.append(pos[-1])
        # punteros del objeto: primero las correcciones, luego los fotogramas recientes
        ptrs = sorted(t.cond, key=dist) + sorted([m for m in t.recent if dist(m) > 0], key=dist)
        ptrs = ptrs[: self.POINTERS]
        diffs = [float(dist(m)) for m in ptrs]
        while len(ptrs) < self.POINTERS:
            ptrs.append(ptrs[-1])
            diffs.append(diffs[-1])
        norm = max(1.0, float(min(t.total, self.POINTERS) - 1))
        ppos = self.ptpos.run(None, {"normalized_diffs": np.asarray(diffs, np.float32) / norm})[0]   # [P, 64]
        ptok = np.stack([m.pointer for m in ptrs]).reshape(self.POINTERS * 4, 1, 64)
        ppos = np.repeat(ppos, 4, axis=0).reshape(self.POINTERS * 4, 1, 64)
        memory = np.concatenate(tokens + [ptok], axis=0).astype(np.float32)
        memory_pos = np.concatenate(pos + [ppos], axis=0).astype(np.float32)
        cur = f["feats2"].reshape(256, -1).T.reshape(-1, 1, 256)
        cur_pos = f["vision_pos_embed"].reshape(256, -1).T.reshape(-1, 1, 256)
        return self.matt.run(None, {"current_vision_features": np.ascontiguousarray(cur),
                                    "current_vision_position_embeddings": np.ascontiguousarray(cur_pos),
                                    "memory": memory, "memory_pos": memory_pos})[0]

    # ---- pasos ----

    def _drop_slips(self, f, feats2, points: "np.ndarray", labels: "np.ndarray", rounds: int = 2):
        """
        Puntos que se salieron del objeto (el final de un trazo hecho deprisa que pisa el fondo): si al quitar uno
        la red queda más segura de su máscara y ese punto cae fuera de ella, sobraba. Se prueba cada punto positivo
        una vez por ronda (el decodificador es ligero); nunca se queda sin puntos positivos.
        """
        for _ in range(rounds):
            pos = np.nonzero(labels == 1)[0]
            if len(pos) < 3:
                break
            base = float(self._decode(f, feats2, points, labels)["iou"].reshape(-1)[0])
            best, drop = base + 0.02, -1
            for i in pos:
                keep = np.arange(len(labels)) != i
                d = self._decode(f, feats2, points[keep], labels[keep])
                iou = float(d["iou"].reshape(-1)[0])
                lr = d["low_res_mask"][0, 0]
                n = lr.shape[0]
                x = int(np.clip(points[i, 0] / self.SIZE * n, 0, n - 1))
                y = int(np.clip(points[i, 1] / self.SIZE * n, 0, n - 1))
                if iou > best and lr[y, x] <= 0:
                    best, drop = iou, i
            if drop < 0:
                break
            keep = np.arange(len(labels)) != drop
            points, labels = points[keep], labels[keep]
        return points, labels

    def look(self, t: Track, frame: int, f, points: "np.ndarray", labels: "np.ndarray") -> "np.ndarray":
        """Solo mira (no recuerda): la máscara que darían estos puntos. Sirve para agrupar trazos en objetos."""
        feats2 = f["feats2_no_mem"] if not (t.cond or t.recent) else self._conditioned(t, frame, f)
        return self._decode(f, feats2, points, labels)["low_res_mask"][0, 0]

    def prompt(self, t: Track, frame: int, f, points: "np.ndarray", labels: "np.ndarray") -> "np.ndarray":
        """Fotograma con trazos: la red dibuja el objeto a partir de los puntos y lo guarda como referencia."""
        feats2 = f["feats2_no_mem"] if not (t.cond or t.recent) else self._conditioned(t, frame, f)
        points, labels = self._drop_slips(f, feats2, points, labels)
        d = self._decode(f, feats2, points, labels)
        t.cond = [m for m in t.cond if m.frame != frame] + [self._remember(frame, f, d, True)]
        return d["low_res_mask"][0, 0]

    def track(self, t: Track, frame: int, f) -> Tuple["np.ndarray", float]:
        """Fotograma sin trazos: se encuentra el objeto con la memoria. Devuelve (logits 256², puntuación).
        La máscara final sale de los logits de 256 ampliados con suavidad (como el modelo original); la salida de
        1024 solo alimenta la memoria: trae texturas de la imagen y cortada en cero deja una rejilla."""
        d = self._decode(f, self._conditioned(t, frame, f), np.zeros((1, 2), np.float32), np.array([-1], np.int32))
        t.recent.append(self._remember(frame, f, d, False))
        return d["low_res_mask"][0, 0], float(d["object_score_logits"].reshape(-1)[0])


_segmenter: Optional[Segmenter] = None


def segmenter(device: str = "auto") -> Segmenter:
    """Una sola copia de las redes por programa (se cargan la primera vez: unos segundos)."""
    global _segmenter
    with _lock:
        if _segmenter is None or (device == "cpu" and _segmenter.device != "cpu"):
            _segmenter = Segmenter(device)
        return _segmenter


def release() -> None:
    """Libera la memoria de las redes (al cerrar Scratching Cat o si el equipo va justo)."""
    global _segmenter
    with _lock, GPU_LOCK:                              # se suelta cuando nadie la está usando en la GPU
        _segmenter = None


# --------------------------------------------------------------------------
# Trazos -> puntos
# --------------------------------------------------------------------------

def stroke_points(strokes: Sequence[Stroke], size: int = Segmenter.SIZE, per_stroke: int = 4,
                  limit: int = 10) -> Tuple["np.ndarray", "np.ndarray"]:
    """Puntos repartidos a lo largo de cada trazo (1 = añadir, 0 = quitar) en coordenadas de la red."""
    pts: List[Tuple[float, float]] = []
    labels: List[int] = []
    for s in strokes:
        if not s.points:
            continue
        p = np.asarray(s.points, np.float32)
        if len(p) == 1:
            samples = p
        else:
            seg = np.linalg.norm(np.diff(p, axis=0), axis=1)
            cum = np.concatenate([[0.0], np.cumsum(seg)])
            n = max(2, min(per_stroke, int(cum[-1] / 0.03) + 2))
            at = np.linspace(0.0, cum[-1], n)
            samples = np.stack([np.interp(at, cum, p[:, 0]), np.interp(at, cum, p[:, 1])], axis=1)
        for x, y in samples:
            pts.append((float(x) * size, float(y) * size))
            labels.append(1 if s.kind == "add" else 0)
    if len(pts) > limit:                               # la red aprendió con pocos clics: con muchos se confunde
        pos = [i for i, v in enumerate(labels) if v == 1]
        neg = [i for i, v in enumerate(labels) if v == 0]
        n_neg = min(len(neg), max(2, limit // 3)) if neg else 0
        n_pos = limit - n_neg
        keep = [pos[int(round(k))] for k in np.linspace(0, len(pos) - 1, min(n_pos, len(pos)))] if pos else []
        if n_neg:
            keep += [neg[int(round(k))] for k in np.linspace(0, len(neg) - 1, n_neg)]
        keep = sorted(set(keep))
        pts, labels = [pts[i] for i in keep], [labels[i] for i in keep]
    return np.asarray(pts, np.float32).reshape(-1, 2), np.asarray(labels, np.int32)


def group_strokes(strokes: Sequence[Stroke], shape: Tuple[int, int] = (256, 256)) -> List[List[Stroke]]:
    """Trazos de «añadir» que se tocan = el mismo objeto. Devuelve una lista de objetos (listas de trazos)."""
    adds = [s for s in strokes if s.kind == "add" and s.points]
    if not adds:
        return []
    drawn = [scratch._draw_strokes(shape, [s], "add") > 0 for s in adds]
    parent = list(range(len(adds)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(adds)):
        for j in range(i + 1, len(adds)):
            if (drawn[i] & drawn[j]).any():
                parent[root(i)] = root(j)
    groups: Dict[int, List[Stroke]] = {}
    for i, s in enumerate(adds):
        groups.setdefault(root(i), []).append(s)
    return list(groups.values())


def _inside(logits: "np.ndarray", strokes: Sequence[Stroke]) -> float:
    """Qué parte de los puntos de estos trazos cae dentro de la máscara (logits de cualquier tamaño cuadrado)."""
    pts, _ = stroke_points(strokes)
    if not len(pts):
        return 0.0
    n = logits.shape[0]
    ix = np.clip((pts[:, 0] / Segmenter.SIZE * n).astype(int), 0, n - 1)
    iy = np.clip((pts[:, 1] / Segmenter.SIZE * n).astype(int), 0, n - 1)
    return float((logits[iy, ix] > 0).mean())


def plan_objects(net: Segmenter, f, frame: int, strokes: Sequence[Stroke]) -> List[List[Stroke]]:
    """
    Agrupa los trazos del fotograma en objetos. Se empieza por los que se tocan; si la máscara de un grupo cubre la
    mayor parte de los trazos de otro (cabeza y piernas de la misma persona, pintadas por separado), se juntan.
    """
    groups = group_strokes(strokes)
    merged = True
    while merged and len(groups) > 1:
        merged = False
        probe_track = net.new_track(1)
        masks = [net.look(probe_track, frame, f, *stroke_points(g)) for g in groups]
        for i in range(len(groups)):
            for j in range(len(groups)):
                if i != j and _inside(masks[i], groups[j]) > 0.6:    # j es una parte de lo que marca i
                    groups[i] = groups[i] + groups[j]
                    del groups[j]
                    merged = True
                    break
            if merged:
                break
    return groups


def object_prompt(obj: Sequence[Stroke], others: Sequence[Sequence[Stroke]], subs: Sequence[Stroke]):
    """
    Puntos de un objeto: sus trazos (+) y los de «quitar» (−). Los trazos de los otros objetos NO se usan como
    negativos: con puntos negativos lejanos la red se desorienta y la máscara crece hacia lo que hay en medio.
    """
    return stroke_points(list(obj) + list(subs))


def clean(mask: "np.ndarray", min_share: float = 0.01) -> "np.ndarray":
    """Quita islas sueltas diminutas (letras o reflejos que la red tomó por error)."""
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 2:
        return mask
    total = stats[1:, cv2.CC_STAT_AREA].sum()
    keep = np.zeros(n, bool)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= min_share * total
    return np.where(keep[labels], 255, 0).astype(np.uint8)


# --------------------------------------------------------------------------
# Análisis (mismo contrato que scratch.analyze: PNG por fotograma en la carpeta de trabajo)
# --------------------------------------------------------------------------

def _to_mask(logits: "np.ndarray", w: int, h: int) -> "np.ndarray":
    m = cv2.resize(logits.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR)
    return np.where(m > 0.0, 255, 0).astype(np.uint8)


def analyze(folder: str, job: Job, start: int, first: int, last: int, direction: str = "forward",
            progress: Optional[scratch.Progress] = None, device: str = "auto") -> int:
    """Scratching Cat con Cat AI. Devuelve cuántos fotogramas quedaron hechos."""
    if not available():
        raise EditorError("Cat AI no está instalado.")
    os.makedirs(folder, exist_ok=True)
    seeds = [s for s in job.strokes if s.frame == start]
    if not any(s.kind == "add" for s in seeds):
        raise EditorError("Pinta al menos un trazo de «añadir» sobre lo que quieres aislar en este fotograma.")
    net = segmenter(device)
    runs: List[Tuple[int, int, int]] = []
    if direction in ("forward", "both"):
        runs.append((start, last, 1))
    if direction in ("backward", "both"):
        runs.append((start, first, -1))
    total = sum(abs(b - a) + 1 for a, b, _ in runs)
    done_count = 0
    done = set(job.done)
    refine = (job.matte_width, job.matte_height) != (job.width, job.height)
    by_frame: Dict[int, List[Stroke]] = {}
    for s in job.strokes:
        by_frame.setdefault(s.frame, []).append(s)
    for a, b, step in runs:
        lo, hi = min(a, b), max(a, b)
        frames = (scratch.read_frames(job, lo, hi, full=True) if step > 0
                  else scratch.read_frames_reverse(job, lo, hi, full=True))
        tracks: List[Track] = []
        objects: List[List[Stroke]] = []
        for index, big in frames:
            f = net.encode(big)
            own = by_frame.get(index, [])
            mask = np.zeros((job.height, job.width), np.uint8)
            if own:
                subs = [s for s in own if s.kind == "sub"]
                planned = plan_objects(net, f, index, own) if any(s.kind == "add" for s in own) else []
                if not tracks:                                   # primer fotograma: un seguimiento por objeto
                    objects = planned
                    tracks = [net.new_track(last - first + 1) for _ in objects]
                    planned_for = list(zip(tracks, objects))
                else:                                            # corrección: a qué objeto toca cada grupo
                    planned_for = []
                    for g in planned:
                        hits = [_inside(net.look(t, index, f, np.zeros((1, 2), np.float32),
                                                 np.array([-1], np.int32)), g) for t in tracks]
                        k = int(np.argmax(hits)) if hits and max(hits) > 0.2 else -1
                        if k < 0:
                            tracks.append(net.new_track(last - first + 1))
                            objects.append(list(g))
                            k = len(tracks) - 1
                        else:
                            objects[k] = objects[k] + list(g)
                        planned_for.append((tracks[k], g))
                    if subs and not planned:                     # solo «quitar»: se aplica a todos
                        planned_for = [(t, []) for t in tracks]
                prompted = set()
                for t, g in planned_for:
                    pts, labels = object_prompt(g, [o for tt, o in zip(tracks, objects) if tt is not t], subs)
                    if not len(pts):
                        continue
                    mask |= _to_mask(net.prompt(t, index, f, pts, labels), job.width, job.height)
                    prompted.add(id(t))
                for t in tracks:
                    if id(t) not in prompted:
                        logits, _score = net.track(t, index, f)
                        mask |= _to_mask(logits, job.width, job.height)
            else:
                for t in tracks:
                    logits, _score = net.track(t, index, f)
                    mask |= _to_mask(logits, job.width, job.height)
            mask = clean(mask)
            sub = scratch._draw_strokes((job.height, job.width), own, "sub")       # «quitar» manda siempre
            mask[sub > 0] = 0
            out = (scratch.refine_edges(big, mask, contrast=EDGE_CONTRAST) if refine and mask.any() else
                   cv2.resize(mask, (job.matte_width, job.matte_height), interpolation=cv2.INTER_LINEAR))
            cv2.imwrite(scratch.frame_file(folder, index), out)
            done.add(index)
            done_count += 1
            if progress is not None and progress(done_count, total) is False:
                job.done = sorted(done)
                job.save(folder)
                return done_count
    job.done = sorted(done)
    job.save(folder)
    return done_count
