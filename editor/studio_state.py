"""
Estado de la aplicación (SIN Qt).

Aquí vive lo que, en una interfaz sin separar, estaría mezclado con ella:
rutas de datos del usuario, ajustes, favoritos, recientes, escenas (marcadores),
historial para reanudar, escaneo de carpetas y modos de reproducción.
Todo se puede probar sin abrir una ventana.
"""
from __future__ import annotations

import json
import logging
import os
import random
import tempfile
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from pyedit.project import AUDIO_EXTS, IMAGE_EXTS, Project, is_image

APP_VENDOR = "KimeraStudios"
OLD_VENDORS = ("VibeCodeLab",)            # nombres anteriores del sello: sus datos se mueven solos
APP_NAME = "CatCinemaStudioPro"
PROJECT_EXT = ".ccsp"

VIDEO_EXTS = (".mp4", ".mkv", ".avi", ".mov", ".m4v", ".ts", ".webm", ".flv", ".wmv")
MEDIA_EXTS = VIDEO_EXTS + tuple(AUDIO_EXTS) + tuple(IMAGE_EXTS)

UI_VERSION = 3                       # sube cuando cambia la apariencia por defecto (ver Settings.load)
THEMES = ("Black Cat Cinema", "Gris Profesional", "OLED Absoluto")
PLAY_MODES = ("Normal", "Repetir", "Aleatorio")
RECENTS_MAX = 10


# --------------------------------------------------------------------------
# Archivos JSON seguros
# --------------------------------------------------------------------------

PORTABLE_MARKER = "portable.txt"     # junto al .exe: la versión portable guarda todo en su carpeta
PORTABLE_DATA = "datos"


def portable_data_dir(exe_dir: str) -> Optional[str]:
    """Carpeta de datos de la versión portable (`datos` junto al .exe) si existe el archivo `portable.txt`; si no, None."""
    if os.path.isfile(os.path.join(exe_dir, PORTABLE_MARKER)):
        return os.path.join(exe_dir, PORTABLE_DATA)
    return None


def packaged_local_dir() -> Optional[str]:
    """Si este Python es de la Microsoft Store (paquete MSIX), Windows desvía en silencio lo que escribe en LOCALAPPDATA
    a «Packages/<paquete>/LocalCache/Local». FFmpeg y los demás programas que lanzamos NO están en el paquete y
    buscarían la ruta de siempre, donde no hay nada (proxies y máscaras fallaban). Devuelve la carpeta real; None si
    no hay paquete (el .exe instalado, Python normal)."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        length = ctypes.c_uint32(0)
        k32 = ctypes.windll.kernel32
        if k32.GetCurrentPackageFamilyName(ctypes.byref(length), None) != 122:     # 122 = falta espacio: SÍ hay paquete
            return None
        buf = ctypes.create_unicode_buffer(length.value)
        if k32.GetCurrentPackageFamilyName(ctypes.byref(length), buf) != 0:
            return None
        local = os.environ.get("LOCALAPPDATA")
        return os.path.join(local, "Packages", buf.value, "LocalCache", "Local") if local and buf.value else None
    except Exception:                                  # noqa: BLE001
        return None


def app_data_dir(base: Optional[str] = None, exe_dir: Optional[str] = None) -> str:
    """Carpeta de datos del usuario (AppData en Windows), o la de la versión portable. Se crea si no existe."""
    if base is None and exe_dir:
        portable = portable_data_dir(exe_dir)
        if portable:
            os.makedirs(portable, exist_ok=True)
            return portable
    if base is None:
        base = packaged_local_dir() or os.environ.get("LOCALAPPDATA")
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".local", "share")
    path = os.path.join(base, APP_VENDOR, APP_NAME)
    if not os.path.isdir(path):                   # ajustes y caché de cuando el sello tenía otro nombre
        for old_vendor in OLD_VENDORS:
            old = os.path.join(base, old_vendor, APP_NAME)
            if os.path.isdir(old):
                try:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    os.replace(old, path)
                    os.rmdir(os.path.dirname(old))      # solo si quedó vacía
                except OSError:
                    pass
                break
    os.makedirs(path, exist_ok=True)
    return path


def write_json_atomic(path: str, data: Any) -> None:
    """Escribe en un archivo temporal y lo renombra: nunca deja un JSON a medias."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def read_json(path: str, default: Any) -> Any:
    """Lee un JSON; si falta o está dañado devuelve `default` (y lo deja en el log)."""
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:
        logging.error("No pude leer %s: %s", path, exc)
        return default


def fmt_time_ms(ms: int) -> str:
    """mm:ss (o h:mm:ss) a partir de milisegundos."""
    sec = max(0, int(ms)) // 1000
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# --------------------------------------------------------------------------
# Ajustes
# --------------------------------------------------------------------------

DEFAULT_SETTINGS: Dict[str, Any] = {
    "default_volume": 0.8,
    "capture_folder": "",            # "" = Imágenes/CatCinemaStudioPro
    "theme": THEMES[0],
    "ui_version": UI_VERSION,
    # Origen NO reproduce solo al abrir un archivo (en un editor el sonido no debe empezar sin pulsar Espacio).
    # Clave nueva a propósito: la antigua «auto_play» venía guardada como True en los ajustes de cada equipo.
    "source_auto_play": False,
    "follow_playhead": True,         # la línea de tiempo sigue al cabezal al reproducir
    "autosave_minutes": 3,           # copia automática del proyecto (0 = desactivada; ver editor/autosave.py)
    "last_tab": 0,
    "snap": True,
    "export_preset": "",
    "export_dir": "",
    "export_container": "",
    "export_rate_mode": "quality",    # tasa de bits del video: quality | vbr | cbr
    "export_rate_kbps": 0,            # 0 = la sugerida para la imagen y el códec
    "export_rate_max_kbps": 0,
    "export_audio_kbps": 0,           # 0 = la de siempre de ese audio (AAC 192, Opus 160, MP3 320)
    "export_audio_rate": 48000,       # 48000 o 44100 (Opus siempre 48000)
    "export_audio_channels": 2,       # 2 = estéreo, 1 = mono
    "export_audio_bits": 16,          # profundidad del PCM (WAV y ProRes): 16 o 24
    "export_enhance": {},             # última mejora usada en Exportar (ver editor/enhance_logic.py)
    "enhance_defaults": {},            # preferencias globales de la mejora (Configuración)
    "enhance_weights_dir": "",         # carpeta extra de modelos .onnx del reescalado con IA
    "use_proxies": False,            # el monitor de programa reproduce proxies cuando existen
    "proxy_height": 540,
    "encoder_mode": "auto",          # auto = NVENC si hay GPU NVIDIA que lo soporte; cpu = solo CPU
    "window_geometry": "",           # hex de saveGeometry()
    "window_state": "",              # hex de saveState() (paneles)
}


class Settings:
    def __init__(self, path: str):
        self.path = path
        self.data: Dict[str, Any] = dict(DEFAULT_SETTINGS)
        self.load()

    def load(self) -> None:
        loaded = read_json(self.path, {})
        if isinstance(loaded, dict):
            if int(loaded.get("ui_version", 1) or 1) < UI_VERSION:
                loaded["theme"] = THEMES[0]            # una vez: quien venía de la beta 0.0 ve el tema nuevo (puede volver al otro)
                loaded["ui_version"] = UI_VERSION
            self.data.update(loaded)
        if self.data.get("theme") not in THEMES:
            self.data["theme"] = THEMES[0]

    def save(self) -> bool:
        try:
            write_json_atomic(self.path, self.data)
            return True
        except OSError as exc:
            logging.error("No pude guardar los ajustes: %s", exc)
            return False

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, DEFAULT_SETTINGS.get(key, default))

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value

    def update(self, values: Dict[str, Any]) -> None:
        self.data.update(values)

    def volume(self) -> float:
        try:
            return max(0.0, min(1.0, float(self.get("default_volume", 0.8))))
        except (TypeError, ValueError):
            return 0.8

    def capture_dir(self) -> str:
        return self.get("capture_folder") or os.path.join(
            os.path.expanduser("~"), "Pictures", "CatCinemaStudioPro")


# --------------------------------------------------------------------------
# Listas del usuario (recientes y posición de reanudación)
# --------------------------------------------------------------------------

def _norm(path: str) -> str:
    return os.path.abspath(path)


def _push_front(items: List[str], path: str, limit: int) -> None:
    path = _norm(path)
    if path in items:
        items.remove(path)
    items.insert(0, path)
    del items[limit:]


class UserLists:
    """Archivos y proyectos recientes, y dónde se quedó cada video (reanudar)."""

    FILES = {
        "recents": "recents.json",
        "recent_projects": "recent_projects.json",
        "history": "history.json",
    }

    def __init__(self, folder: str):
        self.folder = folder
        self.recents: List[str] = []
        self.recent_projects: List[str] = []
        self.history: Dict[str, int] = {}
        self.load()

    def _file(self, key: str) -> str:
        return os.path.join(self.folder, self.FILES[key])

    # ---- guardar / cargar ----------------------------------------------

    def load(self) -> None:
        def paths(key: str) -> List[str]:
            data = read_json(self._file(key), [])
            return [p for p in data if isinstance(p, str) and os.path.exists(p)] \
                if isinstance(data, list) else []

        self.recents = paths("recents")[:RECENTS_MAX]
        self.recent_projects = paths("recent_projects")[:RECENTS_MAX]

        hist = read_json(self._file("history"), {})
        self.history = {str(k): int(v) for k, v in hist.items()
                        if isinstance(hist, dict) and isinstance(v, (int, float))} \
            if isinstance(hist, dict) else {}

    def save(self) -> bool:
        try:
            for key in self.FILES:
                write_json_atomic(self._file(key), getattr(self, key))
            return True
        except OSError as exc:
            logging.error("No pude guardar las listas del usuario: %s", exc)
            return False

    # ---- recientes --------------------------------------------------------

    def add_recent(self, path: str) -> None:
        _push_front(self.recents, path, RECENTS_MAX)

    def add_recent_project(self, path: str) -> None:
        _push_front(self.recent_projects, path, RECENTS_MAX)

    # ---- historial (reanudar donde quedó) ----------------------------------

    def remember_position(self, path: str, position_ms: int) -> None:
        self.history[_norm(path)] = max(0, int(position_ms))

    def resume_position(self, path: str, duration_ms: int = 0) -> int:
        """Dónde reanudar. Si quedó casi al final (o casi al inicio) devuelve 0."""
        pos = self.history.get(_norm(path), 0)
        if pos < 1000 or (duration_ms and pos >= duration_ms - 1000):
            return 0
        return pos


def list_dir(folder: str, exts: Tuple[str, ...] = MEDIA_EXTS) -> Tuple[List[str], List[str]]:
    """Navegador de medios: (subcarpetas, medios) de UNA carpeta, ordenados; las carpetas ocultas se omiten."""
    try:
        names = sorted(os.listdir(folder), key=str.lower)
    except OSError:
        return [], []
    dirs = [os.path.join(folder, n) for n in names if not n.startswith(".") and os.path.isdir(os.path.join(folder, n))]
    files = [os.path.join(folder, n) for n in names if n.lower().endswith(exts) and os.path.isfile(os.path.join(folder, n))]
    return dirs, files


def browser_roots() -> List[Tuple[str, str]]:
    """Ubicaciones del navegador de medios: (nombre, ruta). En Windows las unidades; en otros sistemas la raíz."""
    out: List[Tuple[str, str]] = []
    home = os.path.expanduser("~")
    for name, sub in (("Videos", "Videos"), ("Imágenes", "Pictures"), ("Música", "Music"), ("Descargas", "Downloads"),
                      ("Escritorio", "Desktop"), ("Documentos", "Documents")):
        path = os.path.join(home, sub)
        if os.path.isdir(path):
            out.append((name, path))
    if os.name == "nt":
        import string
        for letter in string.ascii_uppercase:
            drive = f"{letter}:\\"
            if os.path.exists(drive):
                out.append((f"Unidad {letter}:", drive))
    else:
        out.append(("Sistema", os.sep))
    return out


# --------------------------------------------------------------------------
# Modos de reproducción del monitor de origen
# --------------------------------------------------------------------------

def cycle_mode(mode: str) -> str:
    if mode not in PLAY_MODES:
        return PLAY_MODES[0]
    return PLAY_MODES[(PLAY_MODES.index(mode) + 1) % len(PLAY_MODES)]


def next_index(current: int, count: int, mode: str,
               rand: Callable[[int], int] = random.randrange) -> int:
    """Siguiente elemento de la lista según el modo. -1 si la lista está vacía."""
    if count <= 0:
        return -1
    if mode == "Repetir":
        return current if 0 <= current < count else 0
    if mode == "Aleatorio":
        idx = rand(count)
        if count > 1 and idx == current:
            idx = (idx + 1 + rand(count - 1)) % count      # cualquiera menos el actual
        return idx
    return (current + 1) % count


def previous_index(current: int, count: int) -> int:
    if count <= 0:
        return -1
    return count - 1 if current <= 0 else current - 1


# --------------------------------------------------------------------------
# Puntos de edición (saltar entre cortes con ↑ ↓)
# --------------------------------------------------------------------------

def edit_points(project: Project) -> List[float]:
    pts = {0.0}
    for c in project.clips:
        pts.add(round(c.start, 4))
        pts.add(round(c.end, 4))
    return sorted(pts)


def previous_edit(points: List[float], t: float, eps: float = 1e-3) -> float:
    before = [p for p in points if p < t - eps]
    return before[-1] if before else 0.0


def next_edit(points: List[float], t: float, eps: float = 1e-3) -> Optional[float]:
    return next((p for p in points if p > t + eps), None)


# --------------------------------------------------------------------------
# Monitor de origen: marcas de entrada/salida y pista de destino
# --------------------------------------------------------------------------

class SourceMarks:
    """Marcas I/O del archivo abierto en el monitor de origen (milisegundos)."""

    def __init__(self) -> None:
        self.in_ms: Optional[int] = None
        self.out_ms: Optional[int] = None

    def clear(self) -> None:
        self.in_ms = self.out_ms = None

    @staticmethod
    def _clamp(pos: int, duration: int) -> int:
        return max(0, min(int(pos), int(duration))) if duration > 0 else max(0, int(pos))

    def set_in(self, pos_ms: int, duration_ms: int) -> None:
        self.in_ms = self._clamp(pos_ms, duration_ms)
        if self.out_ms is not None and self.out_ms <= self.in_ms:
            self.out_ms = None

    def set_out(self, pos_ms: int, duration_ms: int) -> None:
        self.out_ms = self._clamp(pos_ms, duration_ms)
        if self.in_ms is not None and self.in_ms >= self.out_ms:
            self.in_ms = None

    def span_seconds(self) -> Tuple[float, Optional[float]]:
        """(src_in, src_out) en segundos para insertar en la secuencia. src_out=None: hasta el final."""
        a = (self.in_ms or 0) / 1000.0
        b = None if self.out_ms is None else self.out_ms / 1000.0
        return a, b


def missing_media(project: Project) -> List[str]:
    """Archivos que usan la secuencia o el panel Proyecto y ya no existen (se avisa al abrir un proyecto)."""
    used = {c.path for c in project.clips if c.path} | {p for p in project.media if p}
    return sorted(p for p in used if not os.path.exists(p))


def find_replacements(missing: Iterable[str], folder: str, max_files: int = 50000) -> Dict[str, str]:
    """Busca en `folder` (y sus subcarpetas) un archivo con el mismo nombre que cada medio que falta.
    Si hay varios con ese nombre, gana el que conserva más carpetas de la ruta original."""
    wanted: Dict[str, List[str]] = {}
    for old in missing:
        wanted.setdefault(os.path.basename(old).lower(), []).append(old)
    found: Dict[str, List[str]] = {}
    seen = 0
    for root, _dirs, files in os.walk(folder):
        for name in files:
            seen += 1
            if name.lower() in wanted:
                found.setdefault(name.lower(), []).append(os.path.join(root, name))
        if seen >= max_files:
            break

    def shared_tail(a: str, b: str) -> int:
        pa = os.path.normcase(os.path.dirname(a)).replace("\\", "/").split("/")
        pb = os.path.normcase(os.path.dirname(b)).replace("\\", "/").split("/")
        n = 0
        while n < min(len(pa), len(pb)) and pa[-1 - n] == pb[-1 - n]:
            n += 1
        return n

    out: Dict[str, str] = {}
    for key, olds in wanted.items():
        cands = found.get(key)
        if not cands:
            continue
        for old in olds:
            out[old] = max(cands, key=lambda c: shared_tail(old, c))
    return out


def target_track(project: Project, path: str, has_video: bool) -> int:
    """Pista de destino por defecto: la primera de video (video/imagen) o la primera de audio."""
    if is_image(path) or has_video:
        return project.first_track("video")
    return project.first_track("audio")
