"""Prepara los modelos de la Mejora de video para Cat AI: los pesos de Real-ESRGAN (BSD-3-Clause) pasan a ONNX.

Uso:  python packaging/convert_enhance.py <carpeta de Cat AI> [carpeta de caché de los pesos]
      (la compilación usa «dist/Cat Cinema Studio Pro/catai»; para probar en local, «catai» en la raíz)

PyTorch solo hace falta AQUÍ, para leer los pesos y exportarlos (versión para procesador); el programa no lo lleva:
los modelos convertidos corren con el motor de Cat AI (onnxruntime) en la tarjeta gráfica de cualquier marca o en
el procesador. Los pesos van fijos a su publicación y se comprueba su SHA-256. Cada modelo convertido se compara con
PyTorch en una imagen de otro tamaño (las formas son dinámicas) y, si no da lo mismo, la compilación falla.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
import urllib.request

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

GH = "https://github.com/xinntao/Real-ESRGAN/releases/download"
# archivo de Cat AI: (pesos publicados, SHA-256, arquitectura, parámetros)
MODELS = {
    "general_x4.onnx": (f"{GH}/v0.1.0/RealESRGAN_x4plus.pth",
                        "4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1", "rrdb", (4, 23)),
    "general_x2.onnx": (f"{GH}/v0.2.1/RealESRGAN_x2plus.pth",
                        "49fafd45f8fd7aa8d31ab2a22d14d91b536c34494a5cfe31eb5d89c2fa266abb", "rrdb", (2, 23)),
    "general_fast_x4.onnx": (f"{GH}/v0.2.5.0/realesr-general-x4v3.pth",
                             "8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292", "srvgg", (4, 32)),
    "anime_x4.onnx": (f"{GH}/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth",
                      "f872d837d3c90ed2e05227bed711af5671a6fd1c9f7d7e91c911a61f155e99da", "rrdb", (4, 6)),
    "anime_video_x4.onnx": (f"{GH}/v0.2.5.0/realesr-animevideov3.pth",
                            "b8a8376811077954d82ca3fcf476f1ac3da3e8a68a4f4d71363008000a18b75d", "srvgg", (4, 16)),
}
FOLDER = "enhance"
LICENSE = "LICENSE-RealESRGAN-BSD-3.txt"
HERE = os.path.dirname(os.path.abspath(__file__))


# --------------------------------------------------------------------------
# Las dos arquitecturas, con los mismos nombres de capas que los pesos publicados
# --------------------------------------------------------------------------

class DenseBlock(nn.Module):
    def __init__(self, feat: int = 64, grow: int = 32):
        super().__init__()
        self.conv1 = nn.Conv2d(feat, grow, 3, 1, 1)
        self.conv2 = nn.Conv2d(feat + grow, grow, 3, 1, 1)
        self.conv3 = nn.Conv2d(feat + 2 * grow, grow, 3, 1, 1)
        self.conv4 = nn.Conv2d(feat + 3 * grow, grow, 3, 1, 1)
        self.conv5 = nn.Conv2d(feat + 4 * grow, feat, 3, 1, 1)
        self.lrelu = nn.LeakyReLU(0.2, inplace=True)

    def forward(self, x):
        x1 = self.lrelu(self.conv1(x))
        x2 = self.lrelu(self.conv2(torch.cat((x, x1), 1)))
        x3 = self.lrelu(self.conv3(torch.cat((x, x1, x2), 1)))
        x4 = self.lrelu(self.conv4(torch.cat((x, x1, x2, x3), 1)))
        return self.conv5(torch.cat((x, x1, x2, x3, x4), 1)) * 0.2 + x


class RRDB(nn.Module):
    def __init__(self, feat: int = 64, grow: int = 32):
        super().__init__()
        self.rdb1, self.rdb2, self.rdb3 = DenseBlock(feat, grow), DenseBlock(feat, grow), DenseBlock(feat, grow)

    def forward(self, x):
        return self.rdb3(self.rdb2(self.rdb1(x))) * 0.2 + x


class RRDBNet(nn.Module):
    def __init__(self, scale: int, blocks: int, feat: int = 64, grow: int = 32):
        super().__init__()
        self.scale = scale
        cin = 3 * (4 if scale == 2 else 16 if scale == 1 else 1)
        self.conv_first = nn.Conv2d(cin, feat, 3, 1, 1)
        self.body = nn.Sequential(*[RRDB(feat, grow) for _ in range(blocks)])
        self.conv_body = nn.Conv2d(feat, feat, 3, 1, 1)
        self.conv_up1 = nn.Conv2d(feat, feat, 3, 1, 1)
        self.conv_up2 = nn.Conv2d(feat, feat, 3, 1, 1)
        self.conv_hr = nn.Conv2d(feat, feat, 3, 1, 1)
        self.conv_last = nn.Conv2d(feat, 3, 3, 1, 1)
        self.lrelu = nn.LeakyReLU(0.2, inplace=True)

    def forward(self, x):
        if self.scale == 2:
            x = F.pixel_unshuffle(x, 2)
        elif self.scale == 1:
            x = F.pixel_unshuffle(x, 4)
        feat = self.conv_first(x)
        feat = feat + self.conv_body(self.body(feat))
        feat = self.lrelu(self.conv_up1(F.interpolate(feat, scale_factor=2, mode="nearest")))
        feat = self.lrelu(self.conv_up2(F.interpolate(feat, scale_factor=2, mode="nearest")))
        return self.conv_last(self.lrelu(self.conv_hr(feat)))


class CompactNet(nn.Module):
    def __init__(self, scale: int, convs: int, feat: int = 64):
        super().__init__()
        self.scale = scale
        layers = [nn.Conv2d(3, feat, 3, 1, 1), nn.PReLU(num_parameters=feat)]
        for _ in range(convs):
            layers += [nn.Conv2d(feat, feat, 3, 1, 1), nn.PReLU(num_parameters=feat)]
        layers.append(nn.Conv2d(feat, 3 * scale * scale, 3, 1, 1))
        self.body = nn.ModuleList(layers)
        self.upsampler = nn.PixelShuffle(scale)

    def forward(self, x):
        out = x
        for layer in self.body:
            out = layer(out)
        return self.upsampler(out) + F.interpolate(x, scale_factor=self.scale, mode="nearest")


# --------------------------------------------------------------------------

def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def weights(url: str, digest: str, cache: str) -> str:
    path = os.path.join(cache, url.rsplit("/", 1)[1])
    if not (os.path.isfile(path) and sha256(path) == digest):
        tmp = path + ".part"
        for attempt in range(3):
            try:
                with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as fh:
                    shutil.copyfileobj(r, fh, 1 << 20)
                break
            except OSError as exc:
                if attempt == 2:
                    raise
                print(f"{os.path.basename(path)}: reintento ({exc})")
        got = sha256(tmp)
        if got != digest:
            os.remove(tmp)
            raise SystemExit(f"{os.path.basename(path)}: SHA-256 distinto ({got}); no se incluye")
        os.replace(tmp, path)
    return path


def build(arch: str, params) -> nn.Module:
    scale, depth = params
    return RRDBNet(scale, depth) if arch == "rrdb" else CompactNet(scale, depth)


def convert(dest: str, cache: str) -> None:
    import onnxruntime as ort
    out_dir = os.path.join(dest, FOLDER)
    os.makedirs(out_dir, exist_ok=True)
    torch.manual_seed(0)
    for name, (url, digest, arch, params) in MODELS.items():
        state = torch.load(weights(url, digest, cache), map_location="cpu", weights_only=True)
        state = state.get("params_ema", state.get("params", state))
        net = build(arch, params)
        net.load_state_dict(state, strict=True)
        net.eval()
        path = os.path.join(out_dir, name)
        tmp = path + ".part"
        with torch.no_grad():
            torch.onnx.export(net, torch.rand(1, 3, 64, 64), tmp, input_names=["image"], output_names=["upscaled"],
                              dynamic_axes={"image": {2: "h", 3: "w"}, "upscaled": {2: "H", 3: "W"}},
                              opset_version=17, do_constant_folding=True, dynamo=False)
            x = torch.rand(1, 3, 70, 94)                  # otro tamaño: comprueba que las formas son dinámicas
            ref = net(x).numpy()
        got = ort.InferenceSession(tmp, providers=["CPUExecutionProvider"]).run(None, {"image": x.numpy()})[0]
        diff = float(np.abs(got - ref).max()) if got.shape == ref.shape else float("inf")
        if diff > 1e-3:
            os.remove(tmp)
            raise SystemExit(f"{name}: el modelo convertido no da lo mismo que el original (diferencia {diff})")
        os.replace(tmp, path)
        print(f"{name}: {os.path.getsize(path) / 1e6:.1f} MB · diferencia máxima {diff:.1e} · {sha256(path)[:16]}")
    shutil.copy(os.path.join(HERE, "catai", LICENSE), dest)


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)
    if len(sys.argv) == 3:
        os.makedirs(sys.argv[2], exist_ok=True)
        convert(sys.argv[1], sys.argv[2])
    else:
        with tempfile.TemporaryDirectory(prefix="catai_pesos_") as tmp_cache:
            convert(sys.argv[1], tmp_cache)
