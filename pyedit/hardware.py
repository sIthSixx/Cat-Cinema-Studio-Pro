"""
Aceleración por hardware (SIN Qt): detecta las GPU NVIDIA y decide qué codificador usar.

Idea central: NVENC (codificador de video de las GPU NVIDIA, desde la serie GTX 600 en adelante)
es el estándar de exportación cuando existe; si no, se usa la CPU (libx264 / libx265 / SVT-AV1).
Que FFmpeg *liste* h264_nvenc no prueba que haya una GPU que lo pueda usar (casi todas las
compilaciones lo listan), así que aquí cada codificador se PRUEBA codificando un cuadro de ensayo.

Todo lo que toca procesos externos recibe un `runner` inyectable para poder probarse sin GPU.

Alcance actual: codificación NVENC + decodificación NVDEC (-hwaccel cuda). Los filtros (escala,
composición de capas) siguen en CPU. Pasarlos a CUDA (scale_cuda / overlay_cuda) es trabajo del
motor de render final.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence

from .core import NO_WINDOW, _bin

Runner = Callable[..., "subprocess.CompletedProcess"]

CODECS = ("h264", "hevc", "av1")                      # lo que el usuario elige
CPU_ENCODERS = {"h264": "libx264", "hevc": "libx265", "av1": "libsvtav1"}
GPU_ENCODERS = {"h264": "h264_nvenc", "hevc": "hevc_nvenc", "av1": "av1_nvenc"}
CODEC_LABELS = {"h264": "H.264", "hevc": "H.265 (HEVC)", "av1": "AV1"}

# Velocidades de x264 (las que usa el resto del programa) → presets p1 (rápido) … p7 (lento, mejor)
_NVENC_PRESET = {"ultrafast": "p1", "superfast": "p1", "veryfast": "p2", "faster": "p3", "fast": "p4",
                 "medium": "p5", "slow": "p6", "slower": "p7", "veryslow": "p7"}


# --------------------------------------------------------------------------
# GPU
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class GpuInfo:
    name: str
    driver: str = ""
    vram_mb: int = 0

    @property
    def is_rtx(self) -> bool:
        """RTX = tiene núcleos Tensor / RT (serie 20 en adelante, y las profesionales RTX A / Ada)."""
        n = self.name.upper()
        return bool(re.search(r"\bRTX\b", n))

    @property
    def is_gtx(self) -> bool:
        return bool(re.search(r"\bGTX\b|\bGT\s?\d", self.name.upper()))

    @property
    def generation(self) -> str:
        """Familia aproximada, solo informativa: 'RTX 30', 'RTX 40', 'GTX 16'…"""
        m = re.search(r"\b(RTX|GTX)\s*(?:A|PRO\s*)?(\d{2})\d{2}", self.name.upper())
        if m:
            return f"{m.group(1)} {m.group(2)}"
        return "RTX" if self.is_rtx else ("GTX" if self.is_gtx else "NVIDIA")

    def label(self) -> str:
        extra = f" · {self.vram_mb // 1024} GB" if self.vram_mb >= 1024 else ""
        return f"{self.name}{extra}"


def _default_runner(cmd: Sequence[str], timeout: float = 8.0) -> "subprocess.CompletedProcess":
    return subprocess.run(list(cmd), capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, **NO_WINDOW)


def _nvidia_smi_path() -> Optional[str]:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    if os.name == "nt":                                 # a veces no está en el PATH aunque el driver sí esté
        for base in (os.environ.get("SystemRoot", r"C:\Windows"), os.environ.get("ProgramFiles", r"C:\Program Files")):
            for rel in (r"System32\nvidia-smi.exe", r"NVIDIA Corporation\NVSMI\nvidia-smi.exe"):
                path = os.path.join(base, rel)
                if os.path.isfile(path):
                    return path
    return None


def parse_nvidia_smi(text: str) -> List[GpuInfo]:
    """Lee la salida de `nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader,nounits`."""
    gpus: List[GpuInfo] = []
    for line in (text or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if not parts or not parts[0]:
            continue
        vram = 0
        if len(parts) >= 3:
            try:
                vram = int(float(parts[2]))
            except ValueError:
                vram = 0
        gpus.append(GpuInfo(name=parts[0], driver=parts[1] if len(parts) > 1 else "", vram_mb=vram))
    return gpus


def detect_gpus(runner: Runner = _default_runner, smi: Optional[str] = None) -> List[GpuInfo]:
    """GPU NVIDIA instaladas (lista vacía si no hay o no hay driver)."""
    exe = smi or _nvidia_smi_path()
    if not exe:
        return []
    try:
        res = runner([exe, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader,nounits"])
    except (OSError, subprocess.SubprocessError):
        return []
    if getattr(res, "returncode", 1) != 0:
        return []
    return parse_nvidia_smi(getattr(res, "stdout", "") or "")


# --------------------------------------------------------------------------
# FFmpeg
# --------------------------------------------------------------------------

def parse_encoders(text: str) -> List[str]:
    """Nombres de codificadores de video de la salida de `ffmpeg -encoders`."""
    names: List[str] = []
    for line in (text or "").splitlines():
        m = re.match(r"\s*V[\w.]{5}\s+(\S+)\s", line)
        if m:
            names.append(m.group(1))
    return names


def parse_hwaccels(text: str) -> List[str]:
    lines = (text or "").splitlines()
    out: List[str] = []
    seen_header = False
    for line in lines:
        if line.strip().lower().startswith("hardware acceleration methods"):
            seen_header = True
            continue
        if seen_header and line.strip():
            out.append(line.strip())
    return out


def ffmpeg_encoders(runner: Runner = _default_runner) -> List[str]:
    try:
        res = runner([_bin("ffmpeg"), "-hide_banner", "-encoders"])
    except Exception:                                    # noqa: BLE001 - sin FFmpeg: simplemente no hay datos
        return []
    return parse_encoders(getattr(res, "stdout", "") or "") if getattr(res, "returncode", 1) == 0 else []


def ffmpeg_hwaccels(runner: Runner = _default_runner) -> List[str]:
    try:
        res = runner([_bin("ffmpeg"), "-hide_banner", "-hwaccels"])
    except Exception:                                    # noqa: BLE001
        return []
    return parse_hwaccels(getattr(res, "stdout", "") or "") if getattr(res, "returncode", 1) == 0 else []


def probe_encoder(encoder: str, runner: Runner = _default_runner) -> bool:
    """True si FFmpeg logra codificar de verdad un cuadro de ensayo con ese codificador."""
    try:
        res = runner([_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin",
                      "-f", "lavfi", "-i", "color=c=black:s=640x360:r=30:d=0.2",
                      "-frames:v", "2", "-c:v", encoder, "-f", "null", "-"], 20.0)
    except Exception:                                    # noqa: BLE001
        return False
    return getattr(res, "returncode", 1) == 0


# --------------------------------------------------------------------------
# Perfil de hardware
# --------------------------------------------------------------------------

@dataclass
class HardwareProfile:
    gpus: List[GpuInfo] = field(default_factory=list)
    working: Dict[str, bool] = field(default_factory=dict)      # codificador → ¿funciona aquí?
    hwaccels: List[str] = field(default_factory=list)
    ffmpeg_ok: bool = True

    @property
    def has_nvidia(self) -> bool:
        return bool(self.gpus)

    @property
    def has_rtx(self) -> bool:
        return any(g.is_rtx for g in self.gpus)

    @property
    def cuda_decode(self) -> bool:
        """NVDEC (-hwaccel cuda) sirve si hay GPU NVIDIA y esta compilación de FFmpeg lo trae."""
        return self.has_nvidia and "cuda" in self.hwaccels

    def gpu_encoder(self, codec: str) -> Optional[str]:
        enc = GPU_ENCODERS.get(codec)
        return enc if enc and self.working.get(enc) else None

    def available_codecs(self, allow_gpu: bool = True) -> List[str]:
        """Códecs que se pueden ofrecer: los de CPU siempre (si FFmpeg los trae) y los de GPU si funcionan."""
        out = []
        for codec in CODECS:
            if (allow_gpu and self.gpu_encoder(codec)) or self.working.get(CPU_ENCODERS[codec]):
                out.append(codec)
        return out or ["h264"]

    def summary(self) -> str:
        if not self.ffmpeg_ok:
            return "No se encontró FFmpeg."
        if not self.has_nvidia:
            return "No se detectó una GPU NVIDIA: se exporta con la CPU."
        names = "; ".join(g.label() for g in self.gpus)
        usable = [CODEC_LABELS[c] for c in CODECS if self.gpu_encoder(c)]
        if usable:
            tag = "RTX" if self.has_rtx else "NVIDIA"
            return f"{tag} detectada: {names}. NVENC disponible para {', '.join(usable)}."
        return f"GPU NVIDIA detectada ({names}), pero NVENC no respondió: se usa la CPU. Revisa el driver."


def build_profile(runner: Runner = _default_runner) -> HardwareProfile:
    """Detección completa. Tarda un par de segundos con GPU (prueba cada codificador); hazlo en segundo plano."""
    encoders = ffmpeg_encoders(runner)
    prof = HardwareProfile(ffmpeg_ok=bool(encoders), hwaccels=ffmpeg_hwaccels(runner))
    prof.gpus = detect_gpus(runner)
    for codec in CODECS:
        cpu = CPU_ENCODERS[codec]
        if cpu in encoders:
            prof.working[cpu] = True                      # los de CPU no necesitan prueba
        gpu = GPU_ENCODERS[codec]
        if prof.gpus and gpu in encoders:                 # solo se prueba NVENC si hay GPU NVIDIA
            prof.working[gpu] = probe_encoder(gpu, runner)
    logging.info("Hardware: %s", prof.summary())
    return prof


_profile: Optional[HardwareProfile] = None
_thread: Optional[threading.Thread] = None
_lock = threading.Lock()


def start_detection() -> None:
    """Lanza la detección en un hilo (una sola vez). Llama a get_profile() cuando haga falta el resultado."""
    global _thread
    with _lock:
        if _profile is not None or (_thread is not None and _thread.is_alive()):
            return

        def work() -> None:
            global _profile
            try:
                found = build_profile()
            except Exception:                              # noqa: BLE001
                logging.exception("Falló la detección de hardware")
                found = HardwareProfile(ffmpeg_ok=False)
            with _lock:
                _profile = found

        _thread = threading.Thread(target=work, name="hw-detect", daemon=True)
        _thread.start()


def get_profile(wait: float = 0.0) -> Optional[HardwareProfile]:
    """El perfil detectado, o None si aún no termina (espera hasta `wait` segundos)."""
    start_detection()
    t = _thread
    if _profile is None and t is not None and wait > 0:
        t.join(wait)
    return _profile


def reset_profile(profile: Optional[HardwareProfile] = None) -> None:
    """Para pruebas o para forzar una nueva detección."""
    global _profile, _thread
    with _lock:
        _profile = profile
        _thread = None


# --------------------------------------------------------------------------
# Argumentos de FFmpeg
# --------------------------------------------------------------------------

def choose_encoder(codec: str, profile: Optional[HardwareProfile], mode: str = "auto") -> str:
    """Codificador concreto. mode: 'auto' (GPU si funciona) | 'gpu' (igual, pero lo pide el usuario) | 'cpu'."""
    codec = codec if codec in CODECS else "h264"
    if mode != "cpu" and profile is not None:
        gpu = profile.gpu_encoder(codec)
        if gpu:
            return gpu
    return CPU_ENCODERS[codec]


def video_codec_args(encoder: str, crf: int = 20, preset: str = "medium", container: str = "mp4") -> List[str]:
    """Argumentos -c:v … para el codificador. `crf` es la calidad (menos = mejor); `preset` la velocidad de x264."""
    crf = int(crf)
    if encoder.endswith("_nvenc"):
        p = _NVENC_PRESET.get(preset, "p5")
        # CQ de NVENC se comporta como el CRF de x264 pero ~1–2 puntos más "alto" para igual calidad visual.
        cq = max(1, min(51, crf + 1))
        args = ["-c:v", encoder, "-preset", p, "-tune", "hq", "-rc", "vbr", "-cq", str(cq), "-b:v", "0",
                "-spatial-aq", "1", "-rc-lookahead", "20"]
        if encoder == "h264_nvenc":
            args += ["-profile:v", "high"]
        elif encoder == "hevc_nvenc":
            args += ["-profile:v", "main", "-tag:v", "hvc1"]
        elif encoder == "av1_nvenc":
            args = ["-c:v", encoder, "-preset", p, "-tune", "hq", "-rc", "vbr", "-cq", str(cq), "-b:v", "0"]
        return args + ["-pix_fmt", "yuv420p"]
    if encoder == "libx265":
        return ["-c:v", encoder, "-preset", preset, "-crf", str(crf + 4), "-tag:v", "hvc1", "-pix_fmt", "yuv420p"]
    if encoder == "libsvtav1":
        svt = {"ultrafast": 12, "superfast": 11, "veryfast": 10, "faster": 9, "fast": 8, "medium": 7,
               "slow": 5, "slower": 4, "veryslow": 3}.get(preset, 7)
        return ["-c:v", encoder, "-preset", str(svt), "-crf", str(crf + 12), "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p"]


def decode_args(profile: Optional[HardwareProfile], mode: str = "auto") -> List[str]:
    """Decodificación por GPU (NVDEC). Si el códec de un clip no lo soporta, FFmpeg cae solo a la CPU."""
    if mode != "cpu" and profile is not None and profile.cuda_decode:
        return ["-hwaccel", "cuda"]
    return []
