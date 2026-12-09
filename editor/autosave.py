"""
Copias automáticas del proyecto y recuperación tras un cierre inesperado (SIN Qt).

- Cada pocos minutos, si hay cambios sin guardar, se escribe una copia en <datos>/autosave (las 10 más recientes).
  Es un JSON pequeño: no carga el equipo.
- Al abrir, el programa deja una marca de sesión con su número de proceso y la borra al cerrarse bien. Si al abrir
  encuentra la marca de un proceso que ya no existe, la sesión anterior terminó mal (corte de luz, cuelgue…)
  y se ofrece su última copia.
"""
from __future__ import annotations

import glob
import os
import time
from typing import Dict, List, Optional

from pyedit.project import Project

from .export_logic import safe_filename
from .studio_state import PROJECT_EXT, read_json, write_json_atomic

FOLDER = "autosave"
KEEP = 10
DEFAULT_MINUTES = 3
MINUTES_CHOICES = (0, 1, 2, 3, 5, 10, 15)        # 0 = desactivada
_SESSION_GLOB = "sesion_*.json"
_INFO_SUFFIX = ".info.json"


def folder(data_dir: str) -> str:
    path = os.path.join(data_dir, FOLDER)
    os.makedirs(path, exist_ok=True)
    return path


def _session_path(data_dir: str, pid: int) -> str:
    return os.path.join(folder(data_dir), f"sesion_{pid}.json")


def process_alive(pid: int) -> bool:
    """¿Sigue vivo ese proceso? (sin tocarlo: en Windows solo se consulta su código de salida)."""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, pid)              # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def begin_session(data_dir: str) -> List[Dict]:
    """Marca esta sesión como abierta. Devuelve las sesiones anteriores que no se cerraron bien y dejaron copia
    (la más reciente primero); sus marcas se borran."""
    crashed = []
    for path in glob.glob(os.path.join(folder(data_dir), _SESSION_GLOB)):
        info = read_json(path, {})
        pid = int(info.get("pid", 0) or 0) if isinstance(info, dict) else 0
        if pid == os.getpid() or (pid and process_alive(pid)):
            continue                                                # otra ventana de Cat Cinema abierta ahora
        if isinstance(info, dict) and info.get("copia") and os.path.isfile(info["copia"]):
            crashed.append(info)
        try:
            os.remove(path)
        except OSError:
            pass
    write_json_atomic(_session_path(data_dir, os.getpid()), {"pid": os.getpid(), "inicio": time.time()})
    crashed.sort(key=lambda s: s.get("hora", 0), reverse=True)
    return crashed


def end_session(data_dir: str) -> None:
    """Cierre normal: la marca de sesión desaparece (las copias se quedan, por si acaso)."""
    try:
        os.remove(_session_path(data_dir, os.getpid()))
    except OSError:
        pass


def snapshot(data_dir: str, project: Project, original: Optional[str]) -> str:
    """Guarda una copia del proyecto y la apunta en la marca de sesión. Devuelve su ruta."""
    now = time.time()
    base = safe_filename(project.name or "proyecto", "proyecto")
    path = os.path.join(folder(data_dir), f"{base}_{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}{PROJECT_EXT}")
    project.save(path)
    info = {"copia": path, "original": original or "", "nombre": project.name or base, "hora": now}
    write_json_atomic(path + _INFO_SUFFIX, info)
    write_json_atomic(_session_path(data_dir, os.getpid()), dict(info, pid=os.getpid()))
    prune(data_dir)
    return path


def copies(data_dir: str) -> List[Dict]:
    """Copias automáticas guardadas, la más reciente primero."""
    out = []
    for path in glob.glob(os.path.join(folder(data_dir), "*" + PROJECT_EXT)):
        info = read_json(path + _INFO_SUFFIX, {})
        if not isinstance(info, dict):
            info = {}
        info.setdefault("copia", path)
        info.setdefault("original", "")
        info.setdefault("nombre", os.path.splitext(os.path.basename(path))[0])
        info.setdefault("hora", os.path.getmtime(path))
        out.append(info)
    out.sort(key=lambda i: i["hora"], reverse=True)
    return out


def info_for(path: str) -> Dict:
    """Lo que se sabe de una copia (su proyecto original, si lo tenía)."""
    info = read_json(path + _INFO_SUFFIX, {})
    return info if isinstance(info, dict) else {}


def prune(data_dir: str, keep: int = KEEP) -> None:
    for info in copies(data_dir)[keep:]:
        for p in (info["copia"], info["copia"] + _INFO_SUFFIX):
            try:
                os.remove(p)
            except OSError:
                pass


def clock(ts: float) -> str:
    """Hora legible de una copia: «hoy 21:40» o «07/12 21:40»."""
    t = time.localtime(ts)
    if time.strftime("%Y%m%d", t) == time.strftime("%Y%m%d"):
        return time.strftime("hoy %H:%M", t)
    return time.strftime("%d/%m %H:%M", t)
