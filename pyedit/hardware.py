"""
Aceleración por hardware (SIN Qt): detecta las GPU (NVIDIA, AMD, Intel) y decide qué codificador usar.

Idea central: si hay una GPU que codifica video se usa su codificador — NVENC (NVIDIA), AMF (AMD) o
Quick Sync (Intel) —, empezando por la gráfica con más memoria dedicada; si no, la CPU (libx264 /
libx265 / SVT-AV1). Que FFmpeg *liste* un codificador no prueba que haya una GPU que lo pueda usar
(casi todas las compilaciones los listan todos), así que cada uno se PRUEBA codificando un cuadro de
ensayo, y solo los de las marcas que de verdad hay en el equipo.

Reparto de la carga (CPU + GPU a la vez): la GPU decodifica (NVDEC / D3D11VA) y codifica; la CPU compone
las capas, los efectos y el color con varios hilos. Cada uno hace lo que mejor sabe y ninguno va a tope.

Todo lo que toca procesos externos recibe un `runner` inyectable para poder probarse sin GPU.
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

CODECS = ("h264", "hevc", "av1")                      # los que pueden ir por GPU
# Códecs de la CPU (los de CODECS y los que solo se codifican en la CPU: VP9 para WebM, ProRes para editar, GIF)
CPU_ENCODERS = {"h264": "libx264", "hevc": "libx265", "av1": "libsvtav1",
                "vp9": "libvpx-vp9", "prores": "prores_ks", "gif": "gif"}
ALL_CODECS = tuple(CPU_ENCODERS)
# Codificadores por GPU de cada marca. El orden de preferencia sale de las gráficas que hay (ver encoder_families).
GPU_FAMILIES = {
    "nvenc": {"h264": "h264_nvenc", "hevc": "hevc_nvenc", "av1": "av1_nvenc"},
    "amf": {"h264": "h264_amf", "hevc": "hevc_amf", "av1": "av1_amf"},
    "qsv": {"h264": "h264_qsv", "hevc": "hevc_qsv", "av1": "av1_qsv"},
}
FAMILY_VENDOR = {"nvenc": "nvidia", "amf": "amd", "qsv": "intel"}
FAMILY_LABELS = {"nvenc": "NVENC (GPU NVIDIA)", "amf": "AMF (GPU AMD)", "qsv": "Quick Sync (GPU Intel)"}
GPU_ENCODERS = GPU_FAMILIES["nvenc"]                  # compatibilidad: los de NVIDIA
CODEC_LABELS = {"h264": "H.264", "hevc": "H.265 (HEVC)", "av1": "AV1", "vp9": "VP9", "prores": "ProRes 422 HQ",
                "gif": "GIF"}
VENDOR_IDS = {0x10DE: "nvidia", 0x1002: "amd", 0x1022: "amd", 0x8086: "intel"}
VENDOR_LABELS = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}


def encoder_family(encoder: str) -> Optional[str]:
    """'nvenc' / 'amf' / 'qsv' si el codificador es de GPU; None si es de CPU."""
    for fam in GPU_FAMILIES:
        if encoder.endswith("_" + fam):
            return fam
    return None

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


@dataclass(frozen=True)
class Adapter:
    """Una gráfica de cualquier marca, tal como la ve Windows (DXGI). `index` es su número para -hwaccel_device."""
    name: str
    vendor: str = "other"          # nvidia | amd | intel | other
    vram_mb: int = 0               # memoria de video DEDICADA
    index: int = 0

    @property
    def dedicated(self) -> bool:
        return self.vram_mb >= DEDICATED_MIN_MB

    def label(self) -> str:
        extra = f" · {round(self.vram_mb / 1024)} GB" if self.dedicated else " (integrada)"
        return f"{self.name}{extra}"


def encoder_families(gpus: Sequence[GpuInfo], adapters: Sequence[Adapter]) -> List[str]:
    """Familias de codificadores por GPU a probar, de la gráfica más capaz (más memoria dedicada) a la menos.
    Ej.: portátil con RTX + Intel UHD → ['nvenc', 'qsv']; AMD sola → ['amf']; sin gráficas conocidas → []."""
    ranked = []
    for a in adapters:
        fam = next((f for f, v in FAMILY_VENDOR.items() if v == a.vendor), None)
        if fam:
            ranked.append((a.vram_mb, fam))
    if gpus and not any(fam == "nvenc" for _mb, fam in ranked):    # nvidia-smi la ve aunque DXGI no responda
        ranked.append((max(g.vram_mb for g in gpus), "nvenc"))
    out: List[str] = []
    for _mb, fam in sorted(ranked, key=lambda r: -r[0]):
        if fam not in out:
            out.append(fam)
    return out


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
        if m and m.group(1) == "=":                      # la leyenda («V..... = Video») no es un codificador
            continue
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
    gpus: List[GpuInfo] = field(default_factory=list)            # las NVIDIA según nvidia-smi (driver, VRAM)
    working: Dict[str, bool] = field(default_factory=dict)      # codificador → ¿funciona aquí?
    hwaccels: List[str] = field(default_factory=list)
    ffmpeg_ok: bool = True
    adapters: List[Adapter] = field(default_factory=list)       # TODAS las gráficas (cualquier marca)
    families: List[str] = field(default_factory=list)           # codificadores por GPU, del preferido al último

    @property
    def has_nvidia(self) -> bool:
        return bool(self.gpus) or any(a.vendor == "nvidia" for a in self.adapters)

    @property
    def has_rtx(self) -> bool:
        return any(g.is_rtx for g in self.gpus) or any("RTX" in a.name.upper() for a in self.adapters)

    @property
    def vram_mb(self) -> int:
        """La mayor memoria de video dedicada que hay (0 si solo hay integradas)."""
        sizes = [g.vram_mb for g in self.gpus] + [a.vram_mb for a in self.adapters if a.dedicated]
        return max(sizes, default=0)

    @property
    def cuda_decode(self) -> bool:
        """NVDEC (-hwaccel cuda) sirve si hay GPU NVIDIA y esta compilación de FFmpeg lo trae."""
        return self.has_nvidia and "cuda" in self.hwaccels

    def adapter_for(self, vendor: str) -> Optional[Adapter]:
        """La gráfica de esa marca con más memoria dedicada (la dedicada antes que la integrada)."""
        found = [a for a in self.adapters if a.vendor == vendor]
        return max(found, key=lambda a: a.vram_mb) if found else None

    def hw_decode(self, vendor: Optional[str] = None) -> List[str]:
        """Decodificación por GPU: NVDEC en NVIDIA; D3D11VA (sirve en AMD, Intel y cualquier gráfica con driver
        DirectX 11) en las demás, apuntando a esa gráfica. Sin `vendor`, la gráfica más capaz del equipo.
        Si un clip usa un códec que la GPU no sabe decodificar, FFmpeg lo hace solo en la CPU."""
        if vendor is None:
            ranked = sorted((a for a in self.adapters if a.vendor in VENDOR_LABELS), key=lambda a: -a.vram_mb)
            vendor = ranked[0].vendor if ranked else ("nvidia" if self.gpus else None)
        if vendor == "nvidia" and self.cuda_decode:
            return ["-hwaccel", "cuda"]
        adapter = self.adapter_for(vendor) if vendor else None
        if adapter is not None and "d3d11va" in self.hwaccels:
            return ["-hwaccel", "d3d11va", "-hwaccel_device", str(adapter.index)]
        return []

    def decode_label(self) -> str:
        """Qué gráfica decodifica el video pesado al reproducir ('' si ninguna)."""
        args = self.hw_decode()
        if not args:
            return ""
        if args[1] == "cuda":
            nv = self.adapter_for("nvidia")
            return nv.name if nv else (self.gpus[0].name if self.gpus else "NVIDIA")
        idx = int(args[-1])
        return next((a.name for a in self.adapters if a.index == idx), "la GPU")

    def gpu_encoder(self, codec: str) -> Optional[str]:
        """El codificador por GPU que funciona para ese códec, de la gráfica preferida."""
        for fam in self.families or list(GPU_FAMILIES):
            enc = GPU_FAMILIES[fam].get(codec)
            if enc and self.working.get(enc):
                return enc
        return None

    def available_codecs(self, allow_gpu: bool = True) -> List[str]:
        """Códecs que se pueden ofrecer: los de CPU siempre (si FFmpeg los trae) y los de GPU si funcionan."""
        out = []
        for codec in ALL_CODECS:
            if (allow_gpu and self.gpu_encoder(codec)) or self.working.get(CPU_ENCODERS[codec]):
                out.append(codec)
        return out or ["h264"]

    def _names(self) -> str:
        if self.adapters:
            return "; ".join(a.label() for a in sorted(self.adapters, key=lambda a: -a.vram_mb))
        return "; ".join(g.label() for g in self.gpus)

    def summary(self) -> str:
        if not self.ffmpeg_ok:
            return "No se encontró FFmpeg."
        if not self.adapters and not self.gpus:
            return "No se detectó ninguna GPU: se exporta con la CPU."
        names = self._names()
        by_family: Dict[str, List[str]] = {}
        for codec in CODECS:
            enc = self.gpu_encoder(codec)
            if enc:
                by_family.setdefault(encoder_family(enc) or "", []).append(CODEC_LABELS[codec])
        decode = self.decode_label()
        tail = f" Al reproducir, el video pesado se decodifica en {decode}." if decode else ""
        if by_family:
            tag = "RTX detectada" if self.has_rtx else "GPU detectada"
            uses = "; ".join(f"{FAMILY_LABELS[f]} para {', '.join(c)}" for f, c in by_family.items())
            return f"{tag}: {names}. Exportación por GPU: {uses}.{tail}"
        if self.families:
            return (f"GPU detectada ({names}), pero su codificador de video no respondió: se exporta con la CPU. "
                    f"Revisa el driver.{tail}")
        return f"GPU detectada ({names}), sin codificador de video por hardware: se exporta con la CPU.{tail}"


def build_profile(runner: Runner = _default_runner, adapters: Optional[List[Adapter]] = None) -> HardwareProfile:
    """Detección completa. Tarda un par de segundos con GPU (prueba cada codificador); hazlo en segundo plano.
    `adapters`: las gráficas ya conocidas (pruebas); None = preguntarle a Windows."""
    encoders = ffmpeg_encoders(runner)
    prof = HardwareProfile(ffmpeg_ok=bool(encoders), hwaccels=ffmpeg_hwaccels(runner))
    prof.gpus = detect_gpus(runner)
    prof.adapters = list(display_adapters() if adapters is None else adapters)
    prof.families = encoder_families(prof.gpus, prof.adapters)
    for codec in ALL_CODECS:
        cpu = CPU_ENCODERS[codec]
        if cpu in encoders:
            prof.working[cpu] = True                      # los de CPU no necesitan prueba
        if codec not in CODECS:
            continue                                      # VP9, ProRes y GIF: solo en la CPU
        for fam in prof.families:                         # solo las marcas que hay; se para en la primera que sirve
            gpu = GPU_FAMILIES[fam][codec]
            if gpu in encoders:
                prof.working[gpu] = probe_encoder(gpu, runner)
                if prof.working[gpu]:
                    break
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
    codec = codec if codec in CPU_ENCODERS else "h264"
    if mode != "cpu" and profile is not None and codec in CODECS:
        gpu = profile.gpu_encoder(codec)
        if gpu:
            return gpu
    return CPU_ENCODERS[codec]


RATE_MODES = ("quality", "vbr", "cbr")                # calidad constante · tasa variable · tasa constante


def _rate(rate: Optional[Dict]) -> Optional[tuple]:
    """(modo, tasa, máximo, búfer) en «…k», o None = calidad constante."""
    if not rate or rate.get("mode") not in ("vbr", "cbr"):
        return None
    kbps = max(100, int(rate.get("kbps") or 0) or 8000)
    peak = max(kbps, int(rate.get("max_kbps") or kbps * 1.5)) if rate["mode"] == "vbr" else kbps
    return rate["mode"], f"{kbps}k", f"{peak}k", f"{2 * peak}k"


def video_codec_args(encoder: str, crf: int = 20, preset: str = "medium", container: str = "mp4",
                     rate: Optional[Dict] = None) -> List[str]:
    """Argumentos -c:v … para el codificador. `crf` es la calidad (menos = mejor); `preset` la velocidad de x264.
    `rate`: {"mode": "vbr"|"cbr", "kbps": …, "max_kbps": …} para fijar la tasa de bits; sin él, calidad constante."""
    crf = int(crf)
    rc = _rate(rate)
    if encoder.endswith("_nvenc"):
        p = _NVENC_PRESET.get(preset, "p5")
        # CQ de NVENC se comporta como el CRF de x264 pero ~1–2 puntos más "alto" para igual calidad visual.
        cq = max(1, min(51, crf + 1))
        if rc is None:
            ctl = ["-rc", "vbr", "-cq", str(cq), "-b:v", "0"]
        else:
            ctl = ["-rc", rc[0], "-b:v", rc[1], "-maxrate", rc[2], "-bufsize", rc[3]]
        args = ["-c:v", encoder, "-preset", p, "-tune", "hq", *ctl, "-spatial-aq", "1", "-rc-lookahead", "20"]
        if encoder == "h264_nvenc":
            args += ["-profile:v", "high"]
        elif encoder == "hevc_nvenc":
            args += ["-profile:v", "main", "-tag:v", "hvc1"]
        elif encoder == "av1_nvenc":
            args = ["-c:v", encoder, "-preset", p, "-tune", "hq", *ctl]
        return args + ["-pix_fmt", "yuv420p"]
    if encoder.endswith("_amf"):
        # AMF: cuantizador constante (como el CQ de NVENC). AV1 mide su QP de 0 a 255 (≈ 4 × la escala de 0–63).
        quality = "speed" if preset in ("ultrafast", "superfast", "veryfast") else (
            "balanced" if preset in ("faster", "fast") else "quality")
        args = ["-c:v", encoder, "-usage", "transcoding", "-quality", quality]
        if rc is not None:
            args += ["-rc", "vbr_peak" if rc[0] == "vbr" else "cbr", "-b:v", rc[1], "-maxrate", rc[2],
                     "-bufsize", rc[3]]
            if encoder == "h264_amf":
                args += ["-profile:v", "high"]
            elif encoder == "hevc_amf":
                args += ["-tag:v", "hvc1"]
            return args + ["-pix_fmt", "nv12"]
        args += ["-rc", "cqp"]
        if encoder == "av1_amf":
            q = max(1, min(255, (crf + 12) * 4))
            args += ["-qp_i", str(q), "-qp_p", str(q)]
        else:
            q = max(1, min(51, crf + 1))
            args += ["-qp_i", str(q), "-qp_p", str(min(51, q + 2))]
            if encoder == "h264_amf":
                args += ["-qp_b", str(min(51, q + 4)), "-profile:v", "high"]
            else:
                args += ["-tag:v", "hvc1"]
        return args + ["-pix_fmt", "nv12"]
    if encoder.endswith("_qsv"):
        # Quick Sync: calidad constante inteligente (ICQ) con global_quality; sus velocidades van de veryfast a veryslow.
        # Con tasa de bits: VBR si el máximo es mayor que la tasa, CBR si son iguales.
        p = {"ultrafast": "veryfast", "superfast": "veryfast"}.get(preset, preset)
        if p not in ("veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"):
            p = "medium"
        if rc is None:
            q = max(1, min(51, crf + (12 if encoder == "av1_qsv" else 1)))
            args = ["-c:v", encoder, "-preset", p, "-global_quality", str(q)]
        else:
            args = ["-c:v", encoder, "-preset", p, "-b:v", rc[1], "-maxrate", rc[2], "-bufsize", rc[3]]
            if rc[0] == "cbr":
                args += ["-minrate", rc[1]]
        if encoder == "h264_qsv":
            args += ["-profile:v", "high"]
        elif encoder == "hevc_qsv":
            args += ["-tag:v", "hvc1"]
        return args + ["-pix_fmt", "nv12"]
    if encoder == "libx265":
        if rc is None:
            return ["-c:v", encoder, "-preset", preset, "-crf", str(crf + 4), "-tag:v", "hvc1", "-pix_fmt", "yuv420p"]
        extra = ["-x265-params", "strict-cbr=1"] if rc[0] == "cbr" else []
        return ["-c:v", encoder, "-preset", preset, "-b:v", rc[1], "-maxrate", rc[2], "-bufsize", rc[3], *extra,
                "-tag:v", "hvc1", "-pix_fmt", "yuv420p"]
    if encoder == "libsvtav1":
        svt = {"ultrafast": 12, "superfast": 11, "veryfast": 10, "faster": 9, "fast": 8, "medium": 7,
               "slow": 5, "slower": 4, "veryslow": 3}.get(preset, 7)
        ctl = ["-crf", str(crf + 12)] if rc is None else ["-b:v", rc[1], "-maxrate", rc[2]]
        return ["-c:v", encoder, "-preset", str(svt), *ctl, "-pix_fmt", "yuv420p"]
    if encoder == "libvpx-vp9":
        # «good» con cpu-used 4 y filas en paralelo: buena calidad sin ser eterno; el crf lo trae el preset (escala VP9)
        speed = {"ultrafast": 8, "superfast": 7, "veryfast": 6, "faster": 5, "fast": 5}.get(preset, 4)
        ctl = ["-crf", str(crf), "-b:v", "0"] if rc is None else ["-b:v", rc[1], "-maxrate", rc[2], "-bufsize", rc[3]]
        return ["-c:v", encoder, *ctl, "-deadline", "good", "-cpu-used", str(speed), "-row-mt", "1",
                "-pix_fmt", "yuv420p"]
    if encoder == "prores_ks":
        # ProRes 422 HQ, 10 bits: para seguir editando en otro programa (la tasa de bits la fija el perfil)
        return ["-c:v", "prores_ks", "-profile:v", "3", "-vendor", "apl0", "-pix_fmt", "yuv422p10le"]
    if encoder == "gif":
        return []                                         # el GIF se arma en el grafo (paleta por fotograma)
    if rc is None:
        return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p"]
    extra = ["-x264-params", "nal-hrd=cbr"] if rc[0] == "cbr" else []
    return ["-c:v", "libx264", "-preset", preset, "-b:v", rc[1], "-maxrate", rc[2], "-bufsize", rc[3], *extra,
            "-pix_fmt", "yuv420p"]


def decode_args(profile: Optional[HardwareProfile], mode: str = "auto", encoder: Optional[str] = None) -> List[str]:
    """Decodificación por GPU para exportar. Con `encoder`, en la MISMA gráfica que codifica (NVDEC con NVENC,
    D3D11VA en la AMD con AMF o en la Intel con Quick Sync); sin él, NVDEC si hay NVIDIA.
    Si el códec de un clip no lo soporta, FFmpeg cae solo a la CPU."""
    if mode == "cpu" or profile is None:
        return []
    if encoder is None:
        return ["-hwaccel", "cuda"] if profile.cuda_decode else []
    fam = encoder_family(encoder)
    return profile.hw_decode(FAMILY_VENDOR[fam]) if fam else []


# --------------------------------------------------------------------------
# Reproducción: decodificar con la GPU solo cuando ayuda
# --------------------------------------------------------------------------

# Medido (RTX 3060 portátil, composición a 1280 px): a 60 fps un 4K HEVC pide ~4 núcleos de CPU y con NVDEC ~1,7;
# un 1080p60 H.264, ~1,4 frente a ~0,8. Pero NVDEC tarda ~0,1 s más en arrancar, así que en material ligero
# (720p, 1080p30 H.264) la CPU es mejor: arranca antes y le sobra. Los fotogramas sueltos (pausa, arrastres) van
# siempre por CPU por lo mismo.
GPU_DECODE_CODECS = ("hevc", "av1", "vp9")
PLAYBACK_DECODE_MODES = {"auto": "Automática (GPU para el material pesado)", "cpu": "Solo CPU"}


def playback_needs_gpu(infos: Sequence) -> bool:
    """¿Hay material pesado de decodificar? (más de 1080p, o 1080p a más de 32 fps o en HEVC / AV1 / VP9)"""
    for m in infos:
        if m is None or not getattr(m, "has_video", False):
            continue
        short = min(m.width, m.height) if m.width and m.height else m.height
        heavy = (m.vcodec or "").lower() in GPU_DECODE_CODECS
        if short > 1080 or (short >= 1080 and (m.fps > 32 or heavy)):
            return True
    return False


def playback_decode_args(profile: Optional[HardwareProfile], infos: Sequence, mode: str = "auto") -> List[str]:
    """Argumentos de decodificación para REPRODUCIR la secuencia, solo si el material lo pide: NVDEC en NVIDIA,
    D3D11VA en AMD / Intel (la gráfica más capaz del equipo)."""
    if mode == "cpu" or profile is None or not playback_needs_gpu(infos):
        return []
    return profile.hw_decode()


# --------------------------------------------------------------------------
# GPU dedicada (cualquier marca): para avisar si el equipo no tiene una
# --------------------------------------------------------------------------

DEDICATED_MIN_MB = 2048       # las integradas declaran 128–512 MB «dedicados» (el resto lo toman de la RAM)


def display_adapters() -> List[Adapter]:
    """Cada gráfica real (nombre, marca, MB de memoria dedicada, índice DXGI). Windows; [] si no se sabe."""
    if os.name != "nt":
        return []
    try:
        import ctypes

        class _GUID(ctypes.Structure):
            _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort),
                        ("d", ctypes.c_ubyte * 8)]

        class _Desc1(ctypes.Structure):
            _fields_ = [("Description", ctypes.c_wchar * 128), ("VendorId", ctypes.c_uint),
                        ("DeviceId", ctypes.c_uint), ("SubSysId", ctypes.c_uint), ("Revision", ctypes.c_uint),
                        ("DedicatedVideoMemory", ctypes.c_size_t), ("DedicatedSystemMemory", ctypes.c_size_t),
                        ("SharedSystemMemory", ctypes.c_size_t), ("AdapterLuid", ctypes.c_int64),
                        ("Flags", ctypes.c_uint)]

        iid = _GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
        factory = ctypes.c_void_p()
        if ctypes.windll.dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)) != 0 or not factory:
            return []

        def method(obj, index, *argtypes):
            vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])

        out = []
        i = 0
        while i < 16:
            adapter = ctypes.c_void_p()
            # IDXGIFactory1::EnumAdapters1 (12); IDXGIAdapter1::GetDesc1 (10); IUnknown::Release (2)
            if method(factory, 12, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))(factory, i, ctypes.byref(adapter)) != 0:
                break
            desc = _Desc1()
            if method(adapter, 10, ctypes.POINTER(_Desc1))(adapter, ctypes.byref(desc)) == 0 and not desc.Flags & 2:
                out.append(Adapter(desc.Description.strip(), VENDOR_IDS.get(int(desc.VendorId), "other"),
                                   int(desc.DedicatedVideoMemory) >> 20, i))         # Flags 2 = adaptador por software
            method(adapter, 2)(adapter)
            i += 1
        method(factory, 2)(factory)
        return out
    except Exception:                                      # noqa: BLE001 - es solo para un aviso
        logging.exception("No pude enumerar los adaptadores de pantalla")
        return []


def has_dedicated_gpu(adapters: Optional[List[Adapter]] = None) -> Optional[bool]:
    """True/False si se pudo saber; None si no (en ese caso no se avisa de nada)."""
    if adapters is None:
        prof = _profile                                    # si la detección ya terminó, no se vuelve a preguntar
        adapters = prof.adapters if prof is not None and prof.adapters else display_adapters()
    if not adapters:
        return None
    return any(a.dedicated for a in adapters)
