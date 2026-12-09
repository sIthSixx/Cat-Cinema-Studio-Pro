"""
Lógica (SIN Qt) del campo numérico arrastrable (ScrubField):
arrastrar a izquierda/derecha cambia el número; Mayús va 10 veces más rápido y Ctrl 10 veces más fino;
doble clic para escribir; flechas para subir o bajar un paso.
"""
from __future__ import annotations

import math
import re
from typing import Optional, Tuple

FAST = 10.0          # Mayús
FINE = 0.1           # Ctrl
DRAG_THRESHOLD = 3   # píxeles antes de que un clic se convierta en arrastre


def clamp(value: float, lo: float, hi: float) -> float:
    return min(max(value, lo), hi)


def quantize(value: float, decimals: int) -> float:
    """Redondea a los decimales que se muestran (evita 0.30000000000000004)."""
    return round(value, max(0, decimals))


def multiplier(shift: bool, ctrl: bool) -> float:
    if shift and not ctrl:
        return FAST
    if ctrl and not shift:
        return FINE
    return 1.0


def drag_value(start: float, dx: float, step: float, lo: float, hi: float, decimals: int,
               shift: bool = False, ctrl: bool = False) -> float:
    """Valor tras arrastrar `dx` píxeles desde `start`: cada píxel es un paso (por el multiplicador)."""
    raw = start + dx * step * multiplier(shift, ctrl)
    return quantize(clamp(raw, lo, hi), decimals + (1 if ctrl and not shift else 0))


def step_value(value: float, direction: int, step: float, lo: float, hi: float, decimals: int,
               shift: bool = False, ctrl: bool = False) -> float:
    """Flecha arriba/abajo: un paso (o 10, o una décima)."""
    return quantize(clamp(value + direction * step * multiplier(shift, ctrl), lo, hi), decimals + (1 if ctrl else 0))


def format_value(value: float, decimals: int, prefix: str = "", suffix: str = "") -> str:
    text = f"{value:.{max(0, decimals)}f}" if decimals > 0 else str(int(round(value)))
    if text in ("-0", "-0.0", "-0.00", "-0.000"):
        text = text[1:]
    return f"{prefix}{text}{suffix}"


_NUMBER = re.compile(r"[-+]?(\d+([.,]\d*)?|[.,]\d+)")


def parse_text(text: str) -> Optional[float]:
    """Número escrito por el usuario (acepta coma decimal, sufijos como «%» o «px» y una expresión simple «+10»/«*2»)."""
    t = (text or "").strip().replace(" ", "")
    if not t:
        return None
    m = _NUMBER.search(t)
    if m is None:
        return None
    try:
        value = float(m.group(0).replace(",", "."))
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def apply_typed(current: float, text: str, lo: float, hi: float, decimals: int) -> Optional[float]:
    """Interpreta lo escrito: un número, o un cambio relativo que empieza por «+=» / «-=» / «*» / «/»."""
    t = (text or "").strip().replace(" ", "")
    op = None
    for prefix in ("+=", "-=", "*", "/"):
        if t.startswith(prefix):
            op, t = prefix, t[len(prefix):]
            break
    value = parse_text(t)
    if value is None:
        return None
    if op == "+=":
        value = current + value
    elif op == "-=":
        value = current - value
    elif op == "*":
        value = current * value
    elif op == "/":
        if value == 0:
            return None
        value = current / value
    return quantize(clamp(value, lo, hi), decimals)


def fill_fraction(value: float, lo: float, hi: float) -> float:
    """Qué tanto de la barrita bajo el número se rellena (0-1) dentro del rango cómodo."""
    if hi <= lo:
        return 0.0
    return clamp((value - lo) / (hi - lo), 0.0, 1.0)


def bipolar(lo: float, hi: float) -> Tuple[bool, float]:
    """Si el rango cruza el cero (ej. -100..100), la barrita se rellena desde el centro: devuelve (sí/no, fracción del 0)."""
    if lo < 0 < hi:
        return True, (0 - lo) / (hi - lo)
    return False, 0.0
