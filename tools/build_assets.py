"""Genera assets/splash.png, logo.png, icon.png e icon.ico a partir del arte de César (assets/art/splash_original.png).

Herramienta de desarrollo (necesita Pillow y numpy); el editor solo lee los archivos ya generados de assets/.
  * splash.png  el arte original sin el texto «Loading workspace…» (el programa dibuja su propio estado, que sí cambia).
  * logo.png    la cabeza del gato (fondo transparente) para «Acerca de» y la barra superior.
  * icon.png / icon.ico   la cabeza del gato sobre fondo oscuro con la palabra CAT, con el mismo estilo que el splash.
Si César pone su propio assets/splash.png o assets/icon.ico, el editor los usa tal cual.
"""
from __future__ import annotations

import math
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(os.path.dirname(HERE), "assets")
SRC = os.path.join(ASSETS, "art", "splash_original.png")
CAT_BOX = (140, 160, 440, 440)              # la cabeza del gato dentro del arte original (1536×1024)
LOADING_TEXT_BOX = (50, 900, 400, 945)      # «Loading workspace…» pintado en el arte original
BG = (2, 2, 6)
PURPLE, BLUE, MAGENTA = (176, 72, 255), (60, 150, 255), (230, 60, 255)
SIZES = (16, 24, 32, 48, 64, 128, 256)


def clean_splash(im: Image.Image) -> Image.Image:
    out = im.convert("RGB").copy()
    ImageDraw.Draw(out).rectangle(LOADING_TEXT_BOX, fill=(1, 1, 5))
    return out


def cat_head(im: Image.Image) -> Image.Image:
    """Recorta la cabeza del gato y convierte el negro en transparencia (el brillo pasa a ser el alfa)."""
    crop = np.array(im.convert("RGB").crop(CAT_BOX)).astype(np.float32)
    alpha = np.clip(crop.max(axis=2) * 2.2 - 14, 0, 255)
    rgba = np.dstack([np.clip(crop * 1.0, 0, 255), alpha]).astype(np.uint8)
    img = Image.fromarray(rgba, "RGBA")
    bbox = img.getchannel("A").point(lambda v: 255 if v > 30 else 0).getbbox()
    return img.crop(bbox) if bbox else img


def _gradient(size, c0, c1):
    w, h = size
    t = np.linspace(0, 1, w)[None, :, None]
    arr = (np.array(c0)[None, None, :] * (1 - t) + np.array(c1)[None, None, :] * t) * np.ones((h, 1, 1))
    return Image.fromarray(arr.astype(np.uint8), "RGB")


def wordmark(width: int, height: int) -> Image.Image:
    """«CAT» en letras geométricas finas (la A sin travesaño, como en el splash)."""
    k = 4
    W, H = width * k, height * k
    mask = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(mask)
    lw = int(H * 0.16)
    pad = lw
    gap = int(W * 0.09)
    cell = (W - 2 * pad - 2 * gap) // 3
    top, bot = pad, H - pad
    # C
    x0 = pad
    d.arc((x0, top, x0 + cell, bot), 40, 320, fill=255, width=lw)
    # A (chevron)
    x1 = x0 + cell + gap
    d.line([(x1 + lw // 2, bot), (x1 + cell // 2, top), (x1 + cell - lw // 2, bot)], fill=255, width=lw, joint="curve")
    # T
    x2 = x1 + cell + gap
    d.line([(x2, top + lw // 2), (x2 + cell, top + lw // 2)], fill=255, width=lw)
    d.line([(x2 + cell // 2, top), (x2 + cell // 2, bot)], fill=255, width=lw)
    mask = mask.resize((width, height), Image.LANCZOS)
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    img.paste(_gradient((width, height), (235, 235, 255), (255, 255, 255)).convert("RGBA"), (0, 0), mask)
    return img


def make_icon(head: Image.Image, size: int = 512) -> Image.Image:
    base = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    plate = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(plate).rounded_rectangle((0, 0, size - 1, size - 1), radius=int(size * 0.2), fill=BG + (255,))
    base.alpha_composite(plate)
    # halo suave detrás del gato
    halo = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(halo).ellipse((size * 0.18, size * 0.1, size * 0.82, size * 0.66), fill=(120, 40, 255, 70))
    base.alpha_composite(halo.filter(ImageFilter.GaussianBlur(size * 0.08)))
    hw = int(size * 0.72)
    hh = int(hw * head.height / head.width)
    if hh > size * 0.58:
        hh = int(size * 0.58)
        hw = int(hh * head.width / head.height)
    h = head.resize((hw, hh), Image.LANCZOS)
    base.alpha_composite(h, ((size - hw) // 2, int(size * 0.07)))
    tw, th = int(size * 0.5), int(size * 0.16)
    base.alpha_composite(wordmark(tw, th), ((size - tw) // 2, int(size * 0.76)))
    # rotulo de borde fino
    ImageDraw.Draw(base).rounded_rectangle((2, 2, size - 3, size - 3), radius=int(size * 0.2), outline=(120, 60, 255, 90), width=max(2, size // 128))
    return base


def main() -> None:
    src = Image.open(SRC)
    clean = clean_splash(src)
    clean.resize((1200, 800), Image.LANCZOS).save(os.path.join(ASSETS, "splash.png"))
    head = cat_head(src)
    logo = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    scaled = head.copy()
    scaled.thumbnail((512, 512), Image.LANCZOS)
    logo.alpha_composite(scaled, ((512 - scaled.width) // 2, (512 - scaled.height) // 2))
    logo.save(os.path.join(ASSETS, "logo.png"))
    icon = make_icon(head, 512)
    icon.save(os.path.join(ASSETS, "icon.png"))
    icon.save(os.path.join(ASSETS, "icon.ico"), sizes=[(s, s) for s in SIZES])
    print("assets listos en", ASSETS)


if __name__ == "__main__":
    main()
