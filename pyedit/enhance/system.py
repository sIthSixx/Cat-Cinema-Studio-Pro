"""Pequeños servicios del sistema para renders largos (SIN Qt): no suspender el equipo, aviso sonoro, abrir carpeta."""
from __future__ import annotations

import os
import subprocess

from ..core import NO_WINDOW


def keep_awake(on: bool) -> None:
    """Evita que Windows suspenda el equipo durante un render largo (no hace nada en otros sistemas)."""
    try:
        import ctypes
        es_continuous, es_system = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(es_continuous | (es_system if on else 0))   # type: ignore[attr-defined]
    except Exception:                                    # noqa: BLE001
        pass


def beep() -> None:
    try:
        import winsound
        winsound.MessageBeep()
    except Exception:                                    # noqa: BLE001
        pass


def reveal_in_explorer(path: str) -> None:
    try:
        if os.name == "nt":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)], **NO_WINDOW)
    except Exception:                                    # noqa: BLE001
        pass
