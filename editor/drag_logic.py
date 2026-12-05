"""Lógica (SIN Qt) del arrastre desde el monitor de origen: qué se arrastra (video, audio o ambos) y el «agarre».

* Botones «arrastrar solo video» / «solo audio»  → mode «video» / «audio».
* Mantener pulsado el clic sobre la pantalla      → «agarre» (grab): mode «both», video y audio juntos y sincronizados.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

MIME_EFFECT = "application/x-cat-effect"        # efecto arrastrado desde el panel Efectos: «tipo:clave»
DRAG_MIME = "application/x-catcinema-media"
MODES = ("video", "audio", "both")
MODE_LABELS = {"video": "Solo video", "audio": "Solo audio", "both": "Video + audio"}
GRAB_HOLD_MS = 350            # cuánto hay que mantener el clic para activar el agarre
GRAB_MOVE_PX = 6.0            # y cuánto moverse después para empezar a arrastrar


@dataclass
class DragPayload:
    path: str
    mode: str = "both"
    src_in: float = 0.0
    src_out: Optional[float] = None

    @property
    def label(self) -> str:
        return MODE_LABELS.get(self.mode, "")

    def to_bytes(self) -> bytes:
        return json.dumps({"path": self.path, "mode": self.mode, "in": self.src_in, "out": self.src_out},
                          ensure_ascii=False).encode("utf-8")

    @classmethod
    def from_bytes(cls, data) -> Optional["DragPayload"]:
        """Lee lo que viaja en el arrastre; None si no es válido (nunca lanza)."""
        try:
            raw = json.loads(bytes(data).decode("utf-8"))
            path, mode = raw["path"], raw.get("mode", "both")
            a, b = raw.get("in", 0.0), raw.get("out")
            if not isinstance(path, str) or not path or mode not in MODES:
                return None
            a = max(0.0, float(a or 0.0))
            b = None if b is None else float(b)
            if b is not None and b <= a:
                return None
            return cls(path, mode, a, b)
        except (ValueError, KeyError, TypeError, AttributeError):
            return None


def available_modes(has_video: bool, has_audio: bool, is_image: bool = False) -> dict:
    """Qué botones de arrastre tienen sentido para el medio abierto: {'video': bool, 'audio': bool, 'both': bool}."""
    video = bool(has_video) or is_image
    audio = bool(has_audio) and not is_image
    return {"video": video, "audio": audio, "both": video and audio}


def drop_components(mode: str, has_video: bool, has_audio: bool, is_image: bool = False) -> list:
    """Componentes que se crearán al soltar: lista de «video» y/o «audio» (para los indicadores de destino)."""
    can = available_modes(has_video, has_audio, is_image)
    if mode == "video":
        return ["video"] if can["video"] else []
    if mode == "audio":
        return ["audio"] if can["audio"] else []
    return [k for k in ("video", "audio") if can[k]]


class GrabDetector:
    """Mantener el clic = agarre. Se alimenta con eventos y tiempos (ms), así se prueba sin Qt.

    press → (tras GRAB_HOLD_MS sin soltar) queda «armado» → al moverse GRAB_MOVE_PX se pide empezar el arrastre."""

    def __init__(self, hold_ms: int = GRAB_HOLD_MS, move_px: float = GRAB_MOVE_PX):
        self.hold_ms, self.move_px = hold_ms, move_px
        self._down: Optional[tuple] = None          # (x, y, t_ms)
        self.armed = False

    def press(self, x: float, y: float, t_ms: float) -> None:
        self._down, self.armed = (x, y, t_ms), False

    def tick(self, t_ms: float) -> bool:
        """Llamar con el reloj (p. ej. un temporizador). True en el instante en que se arma."""
        if self._down is not None and not self.armed and t_ms - self._down[2] >= self.hold_ms:
            self.armed = True
            return True
        return False

    def move(self, x: float, y: float, t_ms: float) -> bool:
        """True si hay que empezar a arrastrar ahora (armado y desplazado lo suficiente)."""
        if self._down is None:
            return False
        self.tick(t_ms)
        if not self.armed:
            return False
        dx, dy = x - self._down[0], y - self._down[1]
        if (dx * dx + dy * dy) ** 0.5 >= self.move_px:
            self.reset()
            return True
        return False

    def release(self) -> bool:
        """Devuelve True si el clic fue «corto» (no llegó a armarse): un clic normal."""
        was_click = self._down is not None and not self.armed
        self.reset()
        return was_click

    def reset(self) -> None:
        self._down, self.armed = None, False
