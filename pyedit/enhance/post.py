"""Posproceso de la mejora (SIN Qt): limpieza previa, intensidad de la IA, estabilizador de parpadeo, nitidez y grano.
Usa numpy y OpenCV, que solo se importan al crear el procesador."""
from __future__ import annotations

from typing import Optional

DENOISE_LEVELS = {"Off": None, "Suave": (3, 3, 5, 15), "Medio": (6, 6, 7, 21)}     # (h, hColor, plantilla, búsqueda)
STAB_PARAMS = {"Off": None, "Suave": (0.40, 4, 14), "Medio": (0.55, 6, 20)}        # (alfa, umbral0, umbral1)


def denoise_frame(frame, level: str):
    """Quita bloques y ruido de compresión ANTES de reescalar (la IA no los amplía)."""
    params = DENOISE_LEVELS.get(level)
    if not params:
        return frame
    import cv2
    return cv2.fastNlMeansDenoisingColored(frame, None, params[0], params[1], params[2], params[3])


class PostProcessor:
    """Intensidad de IA → estabilizador temporal → nitidez → textura (grano). Todo sobre fotogramas BGR uint8."""

    def __init__(self, out_w: int, out_h: int, intensity: int = 100, sharp: int = 0, stabilize: str = "Off",
                 grain: int = 0, seed: int = 7):
        import cv2
        import numpy as np
        self.cv2, self.np = cv2, np
        self.w, self.h = int(out_w), int(out_h)
        self.intensity = int(intensity)
        self.sharp = int(sharp)
        self.stab = STAB_PARAMS.get(stabilize)
        self.grain = int(grain)
        self.prev = None
        self.prev_small = None
        self.rng = np.random.default_rng(seed)
        self.sigma = 0.7 + 0.6 * min(self.w, 3840) / 3840.0
        self.gpos = self.gneg = None
        if self.grain > 0:
            amp = self.grain / 100.0 * 4.0
            noise = self.rng.normal(0.0, amp, (self.h + 256, self.w + 256)).astype(np.float32)
            noise = np.rint(cv2.GaussianBlur(noise, (0, 0), 0.6)).astype(np.int16)
            pos = np.clip(noise, 0, 255).astype(np.uint8)
            neg = np.clip(-noise, 0, 255).astype(np.uint8)
            self.gpos = cv2.merge([pos, pos, pos])
            self.gneg = cv2.merge([neg, neg, neg])

    @property
    def active(self) -> bool:
        return self.intensity < 100 or self.sharp > 0 or self.stab is not None or self.grain > 0

    def _stabilize(self, cur):
        cv2, np = self.cv2, self.np
        alpha, t0, t1 = self.stab
        sw, sh = max(1, self.w // 4), max(1, self.h // 4)
        small = cv2.resize(cur, (sw, sh), interpolation=cv2.INTER_AREA)
        if self.prev is None or self.prev_small is None or self.prev.shape != cur.shape:
            self.prev_small = small
            return cur
        diff = cv2.absdiff(small, self.prev_small).max(axis=2)
        diff = cv2.GaussianBlur(diff, (5, 5), 0).astype(np.float32)
        mask = np.clip((t1 - diff) / float(t1 - t0), 0.0, 1.0)
        mask = cv2.resize(mask, (self.w, self.h), interpolation=cv2.INTER_LINEAR) * alpha
        res = np.empty_like(cur)
        band = 256
        for y in range(0, self.h, band):
            y2 = min(self.h, y + band)
            c = cur[y:y2].astype(np.float32)
            p = self.prev[y:y2].astype(np.float32)
            res[y:y2] = np.clip(c + (p - c) * mask[y:y2, :, None] + 0.5, 0, 255).astype(np.uint8)
        self.prev_small = cv2.resize(res, (sw, sh), interpolation=cv2.INTER_AREA)
        return res

    def apply(self, out, src):
        cv2 = self.cv2
        res = out
        if self.intensity < 100:
            base = cv2.resize(src, (self.w, self.h), interpolation=cv2.INTER_CUBIC)
            a = self.intensity / 100.0
            res = cv2.addWeighted(res, a, base, 1.0 - a, 0)
        if self.stab is not None:
            res = self._stabilize(res)
        self.prev = res
        if self.sharp > 0:
            blur = cv2.GaussianBlur(res, (0, 0), self.sigma)
            amt = self.sharp / 100.0 * 0.6
            res = cv2.addWeighted(res, 1.0 + amt, blur, -amt, 0)
        if self.grain > 0:
            ox = int(self.rng.integers(0, 256))
            oy = int(self.rng.integers(0, 256))
            res = cv2.add(res, self.gpos[oy:oy + self.h, ox:ox + self.w])
            res = cv2.subtract(res, self.gneg[oy:oy + self.h, ox:ox + self.w])
        return res


def make_post(out_w: int, out_h: int, quality: dict) -> Optional[PostProcessor]:
    """PostProcessor solo si algún ajuste cambia el resultado (si no, None y se ahorra tiempo)."""
    post = PostProcessor(out_w, out_h, quality.get("intensity", 100), quality.get("sharp", 0),
                         quality.get("stabilize", "Off"), quality.get("grain", 0))
    return post if post.active else None
