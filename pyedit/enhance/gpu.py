"""Monitor de la GPU con nvidia-smi (SIN Qt): temperatura, uso, VRAM y consumo. Es la base de la pausa de seguridad."""
from __future__ import annotations

import shutil
import subprocess
import os
import threading
import time
from typing import Callable, Dict, Optional

from ..core import NO_WINDOW


def find_nvidia_smi() -> Optional[str]:
    path = shutil.which("nvidia-smi")
    if path:
        return path
    for candidate in (r"C:\Windows\System32\nvidia-smi.exe", r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"):
        if os.path.isfile(candidate):
            return candidate
    return None


class GpuMonitor:
    FIELDS = "name,temperature.gpu,power.draw,power.limit,memory.used,memory.total,utilization.gpu,driver_version"

    def __init__(self, name_hint: str = "", exe: Optional[str] = None):
        self.exe = exe if exe is not None else find_nvidia_smi()
        self.hint = (name_hint or "").lower()
        self.stats: Optional[Dict] = None
        self.interval = 3.0
        self._stop = threading.Event()
        self._stop.set()
        self._thread: Optional[threading.Thread] = None

    @staticmethod
    def _num(text: str) -> Optional[float]:
        try:
            return float(text)
        except (TypeError, ValueError):
            return None

    @classmethod
    def parse(cls, output: str, hint: str = "") -> Optional[Dict]:
        """Convierte la salida CSV de nvidia-smi en un diccionario (elige la GPU que coincida con `hint`)."""
        rows = []
        for line in output.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 8:
                rows.append(parts)
        if not rows:
            return None
        row = rows[0]
        for candidate in rows:
            if hint and hint.lower() in candidate[0].lower():
                row = candidate
                break
        n = cls._num
        return {"name": row[0], "temp": n(row[1]), "power": n(row[2]), "power_limit": n(row[3]),
                "mem_used": n(row[4]), "mem_total": n(row[5]), "util": n(row[6]), "driver": row[7], "ts": time.time()}

    def query(self) -> Optional[Dict]:
        if not self.exe:
            return None
        try:
            res = subprocess.run([self.exe, f"--query-gpu={self.FIELDS}", "--format=csv,noheader,nounits"],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                 timeout=6, text=True, **NO_WINDOW)
            return self.parse(res.stdout, self.hint)
        except Exception:                                 # noqa: BLE001
            return None

    @property
    def running(self) -> bool:
        return not self._stop.is_set()

    def start(self, callback: Optional[Callable[[Dict], None]] = None) -> None:
        if self.running:
            return
        self._stop = threading.Event()

        def loop(stop: threading.Event) -> None:
            while not stop.is_set():
                st = self.query()
                self.stats = st
                if callback and st:
                    try:
                        callback(st)
                    except Exception:                     # noqa: BLE001
                        pass
                stop.wait(self.interval)

        self._thread = threading.Thread(target=loop, args=(self._stop,), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.stats = None
