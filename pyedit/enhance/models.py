"""Modelos de IA para reescalar (Mejora de video) con Cat AI (SIN Qt).

Las redes de reescalado van dentro del programa, en la carpeta de Cat AI («enhance»), convertidas a ONNX al compilar
(packaging/convert_enhance.py). Corren con el mismo motor que el resto de Cat AI: la tarjeta gráfica de cualquier
marca (DirectML) o, si no hay, el procesador. No hay que instalar ni descargar nada.

numpy, OpenCV y onnxruntime solo se importan al usarlos: si faltan, el editor sigue funcionando y `environment()`
explica qué falta.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .config import PROFILES, label

ENHANCE_DIR = "enhance"                                  # subcarpeta de los modelos de Cat AI
CREDITS = (
    ("Real-ESRGAN (reescalado de la Mejora de video), Xintao Wang et al. — pesos publicados, convertidos a ONNX",
     "BSD 3-Clause License", "https://github.com/xinntao/Real-ESRGAN"),
)

# (perfil, escala de la red) → modelo y arquitectura («rrdb»: la de máxima calidad; «compact»: la rápida)
MODEL_SPECS: Dict[Tuple[str, int], Dict] = {
    ("General / Real", 4): {"file": "general_x4.onnx", "arch": "rrdb"},
    ("General / Real", 2): {"file": "general_x2.onnx", "arch": "rrdb"},
    ("General rápido", 4): {"file": "general_fast_x4.onnx", "arch": "compact"},
    ("Anime / 2D Graphics", 4): {"file": "anime_x4.onnx", "arch": "rrdb"},
    ("Anime video (rápido)", 4): {"file": "anime_video_x4.onnx", "arch": "compact"},
}

# Tamaño de los trozos (tiles) en que se parte cada fotograma: (GPU, procesador). La red de máxima calidad a x4
# trabaja a 4 veces el tamaño en sus últimas capas, por eso usa trozos más pequeños (menos memoria).
TILES = {("rrdb", 4): (256, 160), ("rrdb", 2): (512, 256), ("compact", 4): (512, 320)}
TILE_PAD = 16                                            # margen de cada trozo: sin costuras entre trozos
MIN_TILE = 96

_weight_folders: List[str] = []


def set_weight_folders(folders: Sequence[str]) -> None:
    """Carpetas extra donde buscar modelos propios (.onnx), además de la de Cat AI que trae el programa."""
    _weight_folders[:] = [f for f in folders if f]


def default_weight_folders(base: str) -> List[str]:
    return [os.path.join(base, "weights"), os.path.join(os.path.dirname(sys.executable), "weights")]


def _search_dirs() -> List[str]:
    out: List[str] = []
    try:
        from .. import catai
        out += [os.path.join(folder, ENHANCE_DIR) for folder in catai._candidates()]
    except Exception:                                    # noqa: BLE001
        pass
    return out + list(_weight_folders)


def local_model_path(file_name: str) -> Optional[str]:
    for folder in _search_dirs():
        candidate = os.path.join(folder, file_name)
        if os.path.isfile(candidate):
            return candidate
    return None


def choose_model_key(profile: str, scale: float) -> Tuple[str, int]:
    """Usa la red x2 (si está) cuando la escala es ≤ 2; si no, la x4."""
    if profile == "General / Real" and scale <= 2.05:
        if local_model_path(MODEL_SPECS[(profile, 2)]["file"]):
            return (profile, 2)
    if (profile, 4) in MODEL_SPECS:
        return (profile, 4)
    return ("General / Real", 4)


def model_status(profile: str, scale: float) -> Dict:
    """{'key','file','present'}: el modelo que se usaría y si está en la carpeta de Cat AI."""
    key = choose_model_key(profile, scale)
    spec = MODEL_SPECS[key]
    return {"key": key, "file": spec["file"], "present": local_model_path(spec["file"]) is not None}


def tile_for(arch: str, net: int, device: str) -> int:
    gpu, cpu = TILES.get((arch, net), (256, 160))
    return gpu if device == "gpu" else cpu


def environment(check_ai: bool = True) -> Dict:
    """Qué hay para cada motor, con mensajes claros (nada se simula).

    check_ai=False no mira el motor de IA: para el modo clásico basta con numpy y OpenCV."""
    info: Dict = {"numpy": False, "cv2": False, "onnxruntime": False, "gpu": False, "models": False,
                  "classic_ok": False, "ai_ok": False, "messages": []}
    msgs: List[str] = info["messages"]
    try:
        import numpy  # noqa: F401
        info["numpy"] = True
    except Exception:                                    # noqa: BLE001
        msgs.append("Falta numpy (pip install numpy).")
    try:
        import cv2  # noqa: F401
        info["cv2"] = True
    except Exception:                                    # noqa: BLE001
        msgs.append("Falta OpenCV (pip install opencv-python).")
    info["classic_ok"] = info["numpy"] and info["cv2"]
    if not check_ai:
        return info
    try:
        from .. import catai
        info["onnxruntime"] = catai.ort is not None
        info["gpu"] = info["onnxruntime"] and catai.gpu_available()
    except Exception:                                    # noqa: BLE001
        pass
    if not info["onnxruntime"]:
        msgs.append("Falta el motor de Cat AI (onnxruntime-directml).")
    info["models"] = all(local_model_path(MODEL_SPECS[(p, 4)]["file"]) for p in PROFILES)
    if not info["models"]:
        msgs.append("Faltan los modelos de la mejora con IA (carpeta «enhance» de Cat AI): vuelve a instalar el "
                    "programa.")
    info["ai_ok"] = bool(info["classic_ok"] and info["onnxruntime"] and info["models"])
    return info


def upscale_tiled(frame, run: Callable, scale: int, tile: int, pad: int = TILE_PAD):
    """Reescala un fotograma BGR (uint8) por trozos iguales con margen; devuelve BGR uint8 × `scale`.

    `run` recibe un trozo RGB float32 [1, 3, h, w] en 0..1 y devuelve [1, 3, h·scale, w·scale]. Todos los trozos
    tienen la misma forma (el borde se completa en espejo), así la tarjeta gráfica prepara la red una sola vez."""
    import numpy as np
    h, w = frame.shape[:2]
    tile = max(8, int(tile))
    pad = max(0, int(pad) // 2 * 2)
    ty, tx = -(-h // tile), -(-w // tile)
    th, tw = -(-h // ty), -(-w // tx)                    # trozos repartidos: no se calcula de más
    th, tw = th + th % 2, tw + tw % 2                    # pares (la red x2 lo necesita)
    hh, ww = ty * th, tx * tw
    mode = "reflect" if min(h, w) > 1 else "edge"
    padded = np.pad(frame, ((pad, pad + hh - h), (pad, pad + ww - w), (0, 0)), mode=mode)
    chw = padded[:, :, ::-1].transpose(2, 0, 1).astype(np.float32)
    chw *= 1.0 / 255.0
    out = np.empty((hh * scale, ww * scale, 3), np.uint8)
    for iy in range(ty):
        for ix in range(tx):
            y0, x0 = iy * th, ix * tw
            window = np.ascontiguousarray(chw[None, :, y0:y0 + th + 2 * pad, x0:x0 + tw + 2 * pad])
            res = run(window)[0]
            core = res[:, pad * scale:(pad + th) * scale, pad * scale:(pad + tw) * scale]
            core = np.clip(core, 0.0, 1.0).transpose(1, 2, 0)[:, :, ::-1]
            out[y0 * scale:(y0 + th) * scale, x0 * scale:(x0 + tw) * scale] = (core * 255.0 + 0.5).astype(np.uint8)
    return out[:h * scale, :w * scale]


class ModelManager:
    """La IA de la mejora con Cat AI: carga la red del perfil, reescala por trozos y, si la tarjeta gráfica no da
    abasto (memoria), usa trozos más pequeños o sigue en el procesador."""

    def __init__(self, status_cb: Optional[Callable[[str], None]] = None, device: str = "auto"):
        from .. import catai
        if catai.ort is None:
            raise RuntimeError("Falta el motor de Cat AI (onnxruntime): la IA de la mejora no puede funcionar.")
        self.catai = catai
        self.device = catai.pick_device(device)
        self.status_cb = status_cb or (lambda text: None)
        self.session = None
        self.key: Optional[Tuple[str, int]] = None
        self.net = 4
        self.arch = "rrdb"
        self.tile = 0
        self.half = False
        self.lock = threading.Lock()

    def _open(self, key: Tuple[str, int]) -> None:
        spec = MODEL_SPECS[key]
        path = local_model_path(spec["file"])
        if path is None:
            raise RuntimeError(f"Falta el modelo de IA «{spec['file']}» (carpeta «enhance» de Cat AI): vuelve a "
                               "instalar el programa o usa el motor «Clásico».")
        self.session = None                              # suelta la red anterior antes de cargar la nueva
        self.session = self.catai._session(path, self.device)
        self.input_name = self.session.get_inputs()[0].name
        self.key, self.net, self.arch = key, key[1], spec["arch"]
        self.tile = tile_for(self.arch, self.net, self.device)

    def use(self, key: Tuple[str, int]) -> Tuple[str, int]:
        """Carga una red concreta (la autoprueba revisa así cada una)."""
        with self.lock:
            if self.session is None or key != self.key:
                where = "la tarjeta gráfica" if self.device == "gpu" else "el procesador"
                self.status_cb(f"Cargando la IA de la mejora ({label(key[0])}, x{key[1]}) en {where}…")
                self._open(key)
            return key

    def ensure(self, profile: str, scale: float) -> Tuple[str, int]:
        return self.use(choose_model_key(profile, scale))

    def _run(self, window):
        return self.session.run(None, {self.input_name: window})[0]

    def enhance(self, frame, out_w: int, out_h: int):
        import cv2
        import numpy as np
        attempts = 0
        while True:
            try:
                out = upscale_tiled(frame, self._run, self.net, self.tile)
                break
            except Exception as exc:                     # noqa: BLE001 - memoria de la GPU, controlador…
                attempts += 1
                if self.device == "gpu" and attempts <= 4 and self.tile > MIN_TILE:
                    self.tile = max(MIN_TILE, int(self.tile * 0.7))
                    self.status_cb(f"La tarjeta gráfica va justa: trozos de {self.tile} px y se reintenta…")
                    continue
                if self.device == "gpu":
                    logging.warning("Mejora con IA: la GPU falló, se sigue en el procesador: %s", exc)
                    self.status_cb("La tarjeta gráfica no pudo con la IA: se sigue en el procesador (más lento)…")
                    self.device = "cpu"
                    self._open(self.key)
                    continue
                raise RuntimeError(f"La IA de la mejora falló: {exc}") from exc
        if out.shape[1] != out_w or out.shape[0] != out_h:
            out = cv2.resize(out, (out_w, out_h), interpolation=cv2.INTER_LANCZOS4)
        return np.ascontiguousarray(out)


class ClassicEnhancer:
    """Reescalado clásico (Lanczos) sin IA: funciona sin GPU y sirve de alternativa y para probar la canalización."""

    key = ("Clásico", 0)
    tile = 0
    half = False

    def __init__(self, status_cb: Optional[Callable[[str], None]] = None):
        self.status_cb = status_cb or (lambda text: None)

    def ensure(self, profile: str, scale: float):
        return self.key

    def enhance(self, frame, out_w: int, out_h: int):
        import cv2
        return cv2.resize(frame, (out_w, out_h), interpolation=cv2.INTER_LANCZOS4)


def make_enhancer(engine: str, status_cb: Optional[Callable[[str], None]] = None):
    """El motor elegido: «ai» (Cat AI) o «classic» (Lanczos)."""
    if engine == "classic":
        return ClassicEnhancer(status_cb)
    logging.info("Cargando la IA de la mejora (Cat AI)…")
    return ModelManager(status_cb)
