"""Lógica sin Qt de los paneles Código de tiempo, Metadatos, Notas, Eventos y Progreso.

Reglas tomadas de los paneles equivalentes de FilmCraft (escritas a nuestra manera)."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from .timeline_logic import fmt_tc

# ---- Código de tiempo ------------------------------------------------------------------------------------------

DISPLAYS: Tuple[Tuple[str, str], ...] = (
    ("timecode", "Código de tiempo"), ("feet35", "Pies + fotogramas 35 mm"), ("feet16", "Pies + fotogramas 16 mm"),
    ("frames", "Fotogramas"), ("samples", "Muestras de audio"), ("seconds", "Segundos"))
MODES: Tuple[Tuple[str, str], ...] = (
    ("current", "Tiempo actual"), ("media", "Tiempo del medio"), ("duration", "Duración"),
    ("inout", "Duración entrada/salida"), ("remaining", "Restante"))
SOURCES: Tuple[Tuple[str, str], ...] = (("active", "Monitor activo"), ("program", "Programa"), ("source", "Origen"))
FEET_FRAMES = {"feet35": 16, "feet16": 40}
SAMPLE_RATE = 48000


@dataclass
class TimecodeRow:
    source: str = "active"
    mode: str = "current"
    display: str = "timecode"

    def to_dict(self) -> dict:
        return {"source": self.source, "mode": self.mode, "display": self.display}

    @classmethod
    def from_dict(cls, d: dict) -> "TimecodeRow":
        ok = lambda v, table, dflt: v if v in {k for k, _ in table} else dflt        # noqa: E731
        return cls(ok(d.get("source"), SOURCES, "active"), ok(d.get("mode"), MODES, "current"),
                   ok(d.get("display"), DISPLAYS, "timecode"))


def format_time(t: float, fps: float, display: str = "timecode") -> str:
    """El tiempo `t` (segundos) en la forma de mostrarlo elegida (como Premiere: código, pies+fotogramas, fotogramas…)."""
    fps = max(1.0, fps)
    t = max(0.0, t)
    frames = int(round(t * fps))
    if display == "frames":
        return str(frames)
    if display == "seconds":
        return f"{t:.3f} s"
    if display == "samples":
        return str(int(round(t * SAMPLE_RATE)))
    if display in FEET_FRAMES:
        per = FEET_FRAMES[display]
        return f"{frames // per}+{frames % per:02d}"
    return fmt_tc(t, fps)


def row_value(row: TimecodeRow, *, fps: float, playhead: float, duration: float, mark_in: Optional[float],
              mark_out: Optional[float], media_time: Optional[float]) -> str:
    """Valor de una fila para un monitor ya elegido. `media_time` es el tiempo en el archivo bajo el cabezal (o None)."""
    a = mark_in if mark_in is not None else 0.0
    b = mark_out if mark_out is not None else duration
    if row.mode == "media":
        return format_time(media_time, fps, row.display) if media_time is not None else "--:--:--:--"
    value = {"current": playhead, "duration": duration, "inout": max(0.0, b - a),
             "remaining": max(0.0, b - playhead)}.get(row.mode, playhead)
    return format_time(value, fps, row.display)


# ---- Metadatos ----------------------------------------------------------------------------------------------------

LOG_FIELDS: Tuple[Tuple[str, str], ...] = (
    ("description", "Descripción"), ("scene", "Escena"), ("shot", "Toma"), ("log_note", "Nota de registro"),
    ("comment", "Comentario"), ("tape", "Nombre de cinta"), ("client", "Cliente"), ("angle", "Ángulo de cámara"))


def clean_meta(values: Dict[str, str]) -> Dict[str, str]:
    """Solo los campos conocidos y con texto (lo vacío se descarta)."""
    keys = {k for k, _ in LOG_FIELDS}
    return {k: str(v).strip() for k, v in values.items() if k in keys and str(v).strip()}


# ---- Notas ----------------------------------------------------------------------------------------------------------

NOTES_MAX = 200_000


def clamp_notes(text: str) -> str:
    return (text or "")[:NOTES_MAX]


# ---- Eventos y progreso ------------------------------------------------------------------------------------------

LEVELS = ("info", "warning", "error")


@dataclass
class LogEntry:
    id: int
    level: str
    message: str
    time: float
    count: int = 1


class EventLog:
    """Avisos y errores del programa, más recientes primero; un mismo mensaje repetido se agrupa («×3»)."""

    CAP = 300

    def __init__(self, clock: Callable[[], float] = time.time):
        self._clock = clock
        self.entries: List[LogEntry] = []
        self._next = 1
        self._lock = threading.Lock()
        self.version = 0

    def add(self, level: str, message: str) -> None:
        level = level if level in LEVELS else "info"
        with self._lock:
            last = self.entries[-1] if self.entries else None
            if last is not None and last.level == level and last.message == message:
                last.count += 1
                last.time = self._clock()
            else:
                self.entries.append(LogEntry(self._next, level, message, self._clock()))
                self._next += 1
                if len(self.entries) > self.CAP:
                    del self.entries[: len(self.entries) - self.CAP]
            self.version += 1

    def clear(self) -> None:
        with self._lock:
            self.entries.clear()
            self.version += 1

    def shown(self, min_level: str = "info") -> List[LogEntry]:
        rank = {l: i for i, l in enumerate(LEVELS)}
        with self._lock:
            return [e for e in reversed(self.entries) if rank[e.level] >= rank.get(min_level, 0)]

    def count(self, level: str) -> int:
        with self._lock:
            return sum(e.count for e in self.entries if e.level == level)


class LogHandler(logging.Handler):
    """Manda al EventLog lo que el programa escribe en su registro (WARNING y ERROR; INFO si se pide)."""

    def __init__(self, log: EventLog, level: int = logging.WARNING):
        super().__init__(level)
        self.log = log

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = "error" if record.levelno >= logging.ERROR else "warning" if record.levelno >= logging.WARNING else "info"
            self.log.add(level, record.getMessage())
        except Exception:                                  # noqa: BLE001 - un fallo del registro nunca rompe la app
            pass


def ago(seconds: float) -> str:
    s = int(max(0, seconds))
    if s < 5:
        return "ahora mismo"
    if s < 60:
        return f"hace {s} s"
    if s < 3600:
        return f"hace {s // 60} min"
    return f"hace {s // 3600} h"


@dataclass
class Job:
    id: int
    name: str
    progress: int = 0                  # 0-100
    status: str = "running"            # running | done | failed | cancelled
    message: str = ""
    cancel: Optional[Callable[[], None]] = None


class JobBoard:
    """Trabajos en segundo plano (exportación, proxies…) con su avance; el panel Progreso los muestra y deja cancelarlos."""

    def __init__(self):
        self.jobs: List[Job] = []
        self._next = 1
        self.version = 0
        self._lock = threading.Lock()

    def start(self, name: str, cancel: Optional[Callable[[], None]] = None) -> int:
        with self._lock:
            job = Job(self._next, name, cancel=cancel)
            self._next += 1
            self.jobs.append(job)
            self.version += 1
            return job.id

    def _get(self, jid: int) -> Optional[Job]:
        return next((j for j in self.jobs if j.id == jid), None)

    def update(self, jid: int, progress: int) -> None:
        with self._lock:
            j = self._get(jid)
            if j is not None and j.status == "running":
                j.progress = max(0, min(100, int(progress)))
                self.version += 1

    def finish(self, jid: int, status: str = "done", message: str = "") -> None:
        with self._lock:
            j = self._get(jid)
            if j is not None:
                j.status = status if status in ("done", "failed", "cancelled") else "done"
                j.message = message
                if j.status == "done":
                    j.progress = 100
                j.cancel = None
                self.version += 1

    def cancel(self, jid: int) -> bool:
        j = self._get(jid)
        if j is None or j.status != "running" or j.cancel is None:
            return False
        j.cancel()
        return True

    def running(self) -> List[Job]:
        return [j for j in self.jobs if j.status == "running"]

    def clear_finished(self) -> int:
        with self._lock:
            keep = [j for j in self.jobs if j.status == "running"]
            n = len(self.jobs) - len(keep)
            self.jobs = keep
            self.version += 1
            return n
