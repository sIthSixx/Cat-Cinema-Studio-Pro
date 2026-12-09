"""
pyedit.budget - Presupuesto del equipo: cuánto puede usar Cat Cinema sin ahogar el PC (SIN Qt).

Se mide la memoria, los núcleos y (si ya se detectó) la VRAM, y el equipo queda en uno de tres niveles:
  * ligero   - poca memoria o pocos núcleos: caché pequeña, vista previa a menor resolución, un solo hilo de análisis.
  * medio    - el caso normal.
  * potente  - mucha memoria y muchos núcleos: más caché y más fotogramas por delante al reproducir.
En TODOS los niveles se deja margen: los análisis en segundo plano usan como mucho una parte de los núcleos y la caché
nunca pasa de una fracción pequeña de la memoria total. Así un equipo potente va más suelto y uno modesto no se ahoga.
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
from dataclasses import dataclass
from typing import Optional

LIGHT, MEDIUM, STRONG = "ligero", "medio", "potente"
TIER_LABELS = {LIGHT: "Equipo ligero", MEDIUM: "Equipo medio", STRONG: "Equipo potente"}


@dataclass(frozen=True)
class Budget:
    tier: str
    ram_mb: int
    cores: int
    vram_mb: int = 0
    frame_cache_mb: int = 256          # caché de fotogramas del monitor de Programa
    lead_frames: int = 24              # fotogramas que la reproducción prepara por delante
    preview_cap: int = 1280            # ancho máximo de la vista previa (px)
    analysis_threads: int = 2          # hilos de FFmpeg en los análisis ligeros (Cat Clipper, reencuadre)
    workers: int = 2                   # tareas pequeñas en paralelo (miniaturas)
    ai_threads: int = 2                # hilos de Cat AI en CPU
    proxy_threads: int = 2             # hilos de FFmpeg al crear proxies (trabajo de fondo: la mitad de los núcleos)
    export_threads: int = 0            # hilos de FFmpeg al exportar (0 = los que FFmpeg decida)

    def summary(self) -> str:
        parts = [f"{self.ram_mb / 1024:.0f} GB de memoria", f"{self.cores} núcleos"]
        if self.vram_mb:
            parts.append(f"{self.vram_mb / 1024:.0f} GB de VRAM")
        return f"{TIER_LABELS[self.tier]} ({', '.join(parts)})"


def total_ram_mb() -> int:
    """Memoria física total en MB (0 si no se puede saber)."""
    try:
        if sys.platform == "win32":
            class _Mem(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = _Mem()
            m.dwLength = ctypes.sizeof(_Mem)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return int(m.ullTotalPhys >> 20)
            return 0
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")) >> 20
    except Exception:                                  # noqa: BLE001
        return 0


def classify(ram_mb: int, cores: int, vram_mb: int = 0) -> Budget:
    """El presupuesto para un equipo con esta memoria (MB), núcleos lógicos y VRAM (MB). Puro: fácil de probar."""
    ram = ram_mb or 8192                               # si no se pudo medir, se supone un equipo normal
    cores = max(1, cores or 2)
    if ram < 8000 or cores <= 4:
        tier = LIGHT
    elif ram >= 24000 and cores >= 12:
        tier = STRONG
    else:
        tier = MEDIUM
    cache = {LIGHT: 128, MEDIUM: 256, STRONG: 512}[tier]
    cache = max(64, min(cache, ram // 16))             # nunca más de 1/16 de la memoria
    return Budget(
        tier=tier, ram_mb=ram_mb, cores=cores, vram_mb=vram_mb,
        frame_cache_mb=cache,
        lead_frames={LIGHT: 12, MEDIUM: 24, STRONG: 36}[tier],
        preview_cap={LIGHT: 960, MEDIUM: 1280, STRONG: 1600}[tier],
        # análisis: 1 hilo en equipos ligeros, 2 (lo de siempre) en los medios, hasta 4 en los potentes
        analysis_threads={LIGHT: 1, MEDIUM: 2, STRONG: max(2, min(4, cores // 4))}[tier],
        workers=max(1, min(4, cores // 4)),
        ai_threads=max(1, min(8, cores // 2)),         # la mitad: deja aire al resto del equipo
        proxy_threads=max(1, min(8, cores // 2)),
        # exportar: rápido pero sin llevar el procesador al 100 % (medido: sin límite FFmpeg lo deja al 100 %).
        # Ligero: todos menos uno (tiene pocos); medio: tres cuartos; potente: todos menos dos.
        export_threads={LIGHT: max(1, cores - 1), MEDIUM: max(2, cores * 3 // 4), STRONG: max(2, cores - 2)}[tier],
    )


HEAVY_CODECS = ("hevc", "av1", "vp9", "prores")


def wants_proxies(b: Budget, width: int, height: int, fps: float = 0.0, vcodec: str = "") -> bool:
    """¿Conviene ofrecer proxies para un video así en este equipo? (la vista previa iría a tirones sin ellos)

    Ligero: más de 1080p, o 1080p a 50/60 fps, o un códec pesado (H.265, AV1…) desde 1080p.
    Medio: 4K, o un códec pesado por encima de 1080p.  Potente: nunca hace falta sugerirlo."""
    short = min(width, height) if width and height else height       # vertical u horizontal: cuenta el lado corto
    heavy_codec = (vcodec or "").lower() in HEAVY_CODECS
    if b.tier == LIGHT:
        return short > 1080 or (short >= 1080 and (fps > 32 or heavy_codec))
    if b.tier == MEDIUM:
        return short >= 2160 or (short > 1080 and heavy_codec)
    return False


_current: Optional[Budget] = None


def current() -> Budget:
    """El presupuesto de este equipo (se calcula una vez; la VRAM entra si la detección de hardware ya terminó)."""
    global _current
    if _current is None:
        vram = 0
        try:
            from . import hardware
            prof = hardware.get_profile()
            if prof is not None:
                vram = prof.vram_mb                      # la gráfica dedicada más grande, de cualquier marca
        except Exception:                              # noqa: BLE001
            pass
        _current = classify(total_ram_mb(), os.cpu_count() or 2, vram)
        logging.info("Presupuesto: %s", _current.summary())
    return _current


def reset(budget: Optional[Budget] = None) -> None:
    """Para pruebas: fija (o vuelve a medir en la próxima llamada) el presupuesto."""
    global _current
    _current = budget


# ---- requisitos recomendados (un aviso, nunca un bloqueo) --------------------------------------------------------

MIN_RAM_GB = 8                # por debajo puede ir mal: se avisa, pero se deja trabajar


def installed_ram_mb() -> int:
    """Memoria INSTALADA en MB (la de los módulos; la «total» de Windows sale algo menor porque una parte la reserva
    el hardware). 0 si no se puede saber."""
    try:
        if sys.platform == "win32":
            kb = ctypes.c_ulonglong(0)
            if ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb)):
                return int(kb.value >> 10)
    except Exception:                                  # noqa: BLE001
        pass
    return total_ram_mb()


def requirement_notes(ram_mb: int, dedicated_gpu: Optional[bool]) -> list:
    """Avisos para un equipo por debajo de lo recomendado (lista vacía si cumple). `dedicated_gpu` None = no se sabe."""
    notes = []
    if 0 < ram_mb < MIN_RAM_GB * 1024 - 256:             # un margen: «8 GB» a veces se ven como 7,9
        gb = f"{ram_mb / 1024:.1f}".replace(".", ",")
        notes.append(f"Este equipo tiene {gb} GB de memoria y se recomiendan al menos {MIN_RAM_GB} GB: "
                     "el programa funciona, pero puede ir lento o cerrarse con proyectos grandes. Activa los proxies "
                     "y cierra otros programas mientras editas.")
    if dedicated_gpu is False:
        notes.append("No se detectó una tarjeta gráfica dedicada: es clave para rendir bien (decodifica el video y "
                     "acelera la exportación). Sin ella todo lo hace el procesador y la vista previa irá más justa; "
                     "los proxies ayudan mucho.")
    return notes
