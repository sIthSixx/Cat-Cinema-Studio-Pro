"""Cola de exportación (SIN Qt): varios trabajos que se renderizan uno tras otro.

Idea tomada de la pestaña Exportar de FilmCraft (Destinos + cola con Iniciar / Detener / Quitar terminados),
escrita a nuestra manera. Cada trabajo guarda una COPIA del proyecto, así que editar mientras se exporta no lo afecta.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

READY, ENCODING, DONE, FAILED, CANCELLED = "ready", "encoding", "done", "failed", "cancelled"
STATUS_LABELS = {READY: "Listo", ENCODING: "Exportando", DONE: "Terminado", FAILED: "Falló", CANCELLED: "Cancelado"}
FINISHED = (DONE, FAILED, CANCELLED)


@dataclass
class QueueItem:
    id: int
    name: str
    output: str
    project: Any
    options: Dict[str, Any]
    in_out: Optional[Tuple[float, float]] = None
    summary: str = ""
    status: str = READY
    progress: int = 0
    message: str = ""

    def label(self) -> str:
        text = STATUS_LABELS.get(self.status, self.status)
        if self.status == ENCODING:
            text += f" {self.progress} %"
        return f"{self.name} — {text}"


@dataclass
class ExportQueue:
    items: List[QueueItem] = field(default_factory=list)
    running: bool = False
    _next_id: int = 1

    # ---- altas y bajas -------------------------------------------------------------------------------
    def add(self, name: str, output: str, project: Any, options: Dict[str, Any],
            in_out: Optional[Tuple[float, float]] = None, summary: str = "") -> QueueItem:
        item = QueueItem(self._next_id, name, output, project, dict(options), in_out, summary)
        self._next_id += 1
        self.items.append(item)
        return item

    def get(self, item_id: int) -> Optional[QueueItem]:
        return next((i for i in self.items if i.id == item_id), None)

    def index(self, item_id: int) -> int:
        return next((n for n, i in enumerate(self.items) if i.id == item_id), -1)

    def move(self, item_id: int, by: int) -> bool:
        """Sube (-1) o baja (+1) un trabajo. Lo que se está exportando no se mueve."""
        n = self.index(item_id)
        m = n + by
        if n < 0 or not 0 <= m < len(self.items) or self.items[n].status == ENCODING or self.items[m].status == ENCODING:
            return False
        self.items[n], self.items[m] = self.items[m], self.items[n]
        return True

    def remove(self, item_id: int) -> bool:
        item = self.get(item_id)
        if item is None or item.status == ENCODING:
            return False
        self.items.remove(item)
        return True

    def clear_finished(self) -> int:
        keep = [i for i in self.items if i.status not in FINISHED]
        n = len(self.items) - len(keep)
        self.items = keep
        return n

    # ---- estado de cada trabajo ----------------------------------------------------------------------
    def cancel(self, item_id: int) -> str:
        """'' si no se pudo; 'now' si se canceló al instante (estaba en espera); 'worker' si hay que parar el render."""
        item = self.get(item_id)
        if item is None:
            return ""
        if item.status == READY:
            item.status = CANCELLED
            return "now"
        if item.status == ENCODING:
            return "worker"
        return ""

    def retry(self, item_id: int) -> bool:
        item = self.get(item_id)
        if item is None or item.status not in (FAILED, CANCELLED):
            return False
        item.status, item.progress, item.message = READY, 0, ""
        return True

    def has_ready(self) -> bool:
        return any(i.status == READY for i in self.items)

    def has_finished(self) -> bool:
        return any(i.status in FINISHED for i in self.items)

    def current(self) -> Optional[QueueItem]:
        return next((i for i in self.items if i.status == ENCODING), None)

    def start(self) -> Optional[QueueItem]:
        """Empieza la cola y devuelve el primer trabajo a renderizar (None si no hay nada en espera)."""
        self.running = True
        return self._begin_next()

    def _begin_next(self) -> Optional[QueueItem]:
        if not self.running:
            return None
        item = next((i for i in self.items if i.status == READY), None)
        if item is None:
            self.running = False
            return None
        item.status, item.progress = ENCODING, 0
        return item

    def stop(self) -> None:
        """Detener: no se lanza ningún trabajo más (el que está exportando lo para quien llama con cancel)."""
        self.running = False

    def finish(self, item_id: int, status: str, message: str = "") -> Optional[QueueItem]:
        """Anota cómo terminó un trabajo y devuelve el siguiente a renderizar (si la cola sigue en marcha)."""
        item = self.get(item_id)
        if item is not None:
            item.status = status
            item.message = message
            if status == DONE:
                item.progress = 100
        return self._begin_next()

    def set_progress(self, item_id: int, percent: int) -> None:
        item = self.get(item_id)
        if item is not None and item.status == ENCODING:
            item.progress = max(0, min(100, int(percent)))
