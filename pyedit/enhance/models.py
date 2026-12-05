"""Modelos de IA para reescalar (Real-ESRGAN) y su carga en la GPU (SIN Qt).

`torch`, `basicsr` y `realesrgan` solo se importan cuando de verdad se usa la IA: si no están instalados el editor
sigue funcionando y `environment()` explica qué falta.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .config import PROFILES

GH = "https://github.com/xinntao/Real-ESRGAN/releases/download"
MODEL_SPECS: Dict[Tuple[str, int], Dict] = {
    ("General / Real", 4): {"file": "RealESRGAN_x4plus.pth", "url": f"{GH}/v0.1.0/RealESRGAN_x4plus.pth",
                            "arch": "rrdb", "blocks": 23},
    ("General / Real", 2): {"file": "RealESRGAN_x2plus.pth", "url": f"{GH}/v0.2.1/RealESRGAN_x2plus.pth",
                            "arch": "rrdb", "blocks": 23},
    ("General rápido", 4): {"file": "realesr-general-x4v3.pth", "url": f"{GH}/v0.2.5.0/realesr-general-x4v3.pth",
                            "arch": "srvgg", "convs": 32},
    ("Anime / 2D Graphics", 4): {"file": "RealESRGAN_x4plus_anime_6B.pth",
                                 "url": f"{GH}/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth", "arch": "rrdb", "blocks": 6},
    ("Anime video (rápido)", 4): {"file": "realesr-animevideov3.pth", "url": f"{GH}/v0.2.5.0/realesr-animevideov3.pth",
                                  "arch": "srvgg", "convs": 16},
}

_weight_folders: List[str] = []


def set_weight_folders(folders: Sequence[str]) -> None:
    """Carpetas donde buscar los .pth (la de datos del usuario, `weights` junto al programa…)."""
    _weight_folders[:] = [f for f in folders if f]


def default_weight_folders(base: str) -> List[str]:
    return [os.path.join(base, "weights"), os.path.join(os.path.dirname(sys.executable), "weights")]


def local_model_path(file_name: str) -> Optional[str]:
    for folder in _weight_folders:
        candidate = os.path.join(folder, file_name)
        if os.path.exists(candidate):
            return candidate
    return None


def choose_model_key(profile: str, scale: float) -> Tuple[str, int]:
    """Usa el modelo x2plus (si está) cuando la escala es ≤ 2; si no, el x4."""
    if profile == "General / Real" and scale <= 2.05:
        if local_model_path(MODEL_SPECS[(profile, 2)]["file"]):
            return (profile, 2)
    if (profile, 4) in MODEL_SPECS:
        return (profile, 4)
    return ("General / Real", 4)


def model_status(profile: str, scale: float) -> Dict:
    """{'key','file','present','url'}: el modelo que se usaría y si ya está en disco (si no, se descarga la primera vez)."""
    key = choose_model_key(profile, scale)
    spec = MODEL_SPECS[key]
    return {"key": key, "file": spec["file"], "present": local_model_path(spec["file"]) is not None, "url": spec["url"]}


def pick_tile(free_bytes: float, half: bool = True) -> int:
    """Tamaño de tile según la VRAM libre (menos VRAM → tiles más pequeños)."""
    gb = free_bytes / (1024 ** 3)
    base = 200
    for limit, tile in ((14, 800), (10, 640), (7, 512), (5, 400), (3.5, 300)):
        if gb >= limit:
            base = tile
            break
    return base if half else int(base * 0.75)


def environment(check_ai: bool = True) -> Dict:
    """Qué hay instalado para cada modo, con mensajes claros (nada se simula).

    check_ai=False no importa torch (que tarda): para el modo clásico basta con numpy y OpenCV."""
    info: Dict = {"numpy": False, "cv2": False, "torch": False, "cuda": False, "realesrgan": False,
                  "gpu_name": "", "vram_gb": 0.0, "classic_ok": False, "ai_ok": False, "messages": []}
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
        import torch
        info["torch"] = True
        if torch.cuda.is_available():
            info["cuda"] = True
            props = torch.cuda.get_device_properties(0)
            info["gpu_name"] = props.name
            info["vram_gb"] = round(props.total_memory / 1024 ** 3, 1)
        else:
            msgs.append("PyTorch no ve ninguna GPU NVIDIA con CUDA: la IA iría en CPU (muy lenta).")
    except Exception:                                    # noqa: BLE001
        msgs.append("Falta PyTorch con CUDA (pip install torch --index-url https://download.pytorch.org/whl/cu121).")
    try:
        import basicsr  # noqa: F401
        import realesrgan  # noqa: F401
        info["realesrgan"] = True
    except Exception:                                    # noqa: BLE001
        msgs.append("Faltan basicsr y realesrgan (pip install basicsr realesrgan).")
    info["ai_ok"] = bool(info["classic_ok"] and info["torch"] and info["cuda"] and info["realesrgan"])
    return info


class ModelManager:
    """Carga el modelo en la GPU, elige el tile según la VRAM y se recupera si se acaba la memoria."""

    def __init__(self, status_cb: Optional[Callable[[str], None]] = None):
        import torch                                     # falla con ImportError claro si no está instalado
        self.torch = torch
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.status_cb = status_cb or (lambda text: None)
        self.upsampler = None
        self.key: Optional[Tuple[str, int]] = None
        self.tile = 0
        self.half = False
        self.lock = threading.Lock()

    def _build(self, path: str, key: Tuple[str, int], half: bool, tile: int):
        from basicsr.archs.rrdbnet_arch import RRDBNet
        from realesrgan import RealESRGANer
        from realesrgan.archs.srvgg_arch import SRVGGNetCompact
        spec = MODEL_SPECS[key]
        net = key[1]
        if spec["arch"] == "srvgg":
            arch = SRVGGNetCompact(num_in_ch=3, num_out_ch=3, num_feat=64, num_conv=spec["convs"], upscale=net, act_type="prelu")
        else:
            arch = RRDBNet(num_in_ch=3, num_out_ch=3, num_feat=64, num_block=spec["blocks"], num_grow_ch=32, scale=net)
        return RealESRGANer(scale=net, model_path=path, model=arch, tile=tile, tile_pad=16, pre_pad=0,
                            half=half, device=self.device)

    @staticmethod
    def _fp16_ok(up, net: int) -> bool:
        """Si FP16 produce basura (NaN), la salida no conserva el brillo de la entrada."""
        import numpy as np
        g = np.tile(np.linspace(40, 215, 96, dtype=np.uint8), (96, 1))
        img = np.stack([g, g, g], axis=2)
        out, _ = up.enhance(img, outscale=net)
        return abs(float(out.mean()) - float(img.mean())) < 30

    def ensure(self, profile: str, scale: float) -> Tuple[str, int]:
        with self.lock:
            key = choose_model_key(profile, scale)
            if self.upsampler is not None and key == self.key:
                return key
            spec = MODEL_SPECS[key]
            net = key[1]
            self.status_cb(f"Cargando perfil de IA ({key[0]}, x{net}) en la VRAM…")
            path = local_model_path(spec["file"]) or spec["url"]      # sin archivo local se descarga una vez
            self.upsampler = None
            cuda = self.device.type == "cuda"
            if cuda:
                self.torch.cuda.empty_cache()
                free = self.torch.cuda.mem_get_info()[0]
            else:
                free = 0
            half = cuda
            tile = pick_tile(free, half) if cuda else 200
            up = self._build(path, key, half, tile)
            if half and not self._fp16_ok(up, net):
                half = False
                tile = pick_tile(free, half)
                up = self._build(path, key, half, tile)
            self.upsampler, self.key, self.tile, self.half = up, key, tile, half
            return key

    def enhance(self, frame, out_w: int, out_h: int):
        import cv2
        outscale = out_w / frame.shape[1]
        attempts = 0
        while True:
            try:
                out, _ = self.upsampler.enhance(frame, outscale=outscale)
                break
            except RuntimeError as exc:
                if "out of memory" in str(exc).lower():
                    attempts += 1
                    if self.tile <= 128 or attempts > 6:
                        raise RuntimeError("La GPU se quedó sin memoria (VRAM) incluso con el tile mínimo. Cierra otros "
                                           "programas que usen la GPU o elige una resolución menor.") from exc
                    self.tile = max(128, int(self.tile * 0.7))
                    self.upsampler.tile_size = self.tile
                    if self.device.type == "cuda":
                        self.torch.cuda.empty_cache()
                    self.status_cb(f"Poca VRAM: reduciendo el tile a {self.tile}px y reintentando…")
                    continue
                raise
        if out.shape[1] != out_w or out.shape[0] != out_h:
            out = cv2.resize(out, (out_w, out_h), interpolation=cv2.INTER_LANCZOS4)
        return out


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
    """El motor elegido: «ai» (Real-ESRGAN) o «classic» (Lanczos)."""
    if engine == "classic":
        return ClassicEnhancer(status_cb)
    logging.info("Cargando el motor de IA…")
    return ModelManager(status_cb)
