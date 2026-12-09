"""
pyedit.clipper - Cat Clipper: saca solo los mejores momentos de la grabación de un directo (SIN Qt, sin internet).

1. **Escucha y mira, ligero.** Una pasada de FFmpeg saca el nivel del audio cada medio segundo (audio reducido a
   4 kHz) y otra mira solo los fotogramas clave en miniatura (32x18) para medir el movimiento. Nada de decodificar el
   video entero: un directo de horas se analiza sin exprimir el equipo.
2. **Puntúa.** Cada instante vale más cuanto más se sale de lo normal en ESE tramo del directo (gritos, risas,
   emoción: el nivel normal se mide con una mediana móvil de 2 minutos) y cuanto más se mueve la imagen. Los
   silencios restan.
3. **Elige ventanas.** Para la duración pedida (shorts ~30 s, horizontal ~60-90 s) busca las ventanas con más
   picos y más interés sostenido, sin solaparse. El pico queda hacia el 60 % del clip: se ve lo que lleva a él y la
   reacción. Los bordes se ajustan a una pausa cercana para no cortar a media frase.
4. **Opcional, con Cat AI (voz).** Solo los mejores candidatos (no el directo entero) se transcriben: risas,
   exclamaciones, «clipéalo» y las palabras clave que dé la persona suben la nota. También da un título.

`find` es puro (no toca ningún proyecto). La edición y exportación de cada clip está en `editor.clipper_export`.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple

from .core import NO_WINDOW, EditorError, _bin, probe

try:
    import numpy as np
except Exception:                                      # noqa: BLE001
    np = None                                          # type: ignore[assignment]

log = logging.getLogger(__name__)

STEP = 0.5                       # resolución del análisis (s)
RATE = 4000                      # Hz del audio de análisis (de sobra para medir el volumen)
BASELINE = 120.0                 # ventana de la mediana móvil (s): «lo normal» en ese tramo del directo
SILENT_DB = -45.0
PEAK_AT = 0.6                    # el pico cae hacia el 60 % del clip
SNAP_BEFORE, SNAP_AFTER = 2.5, 1.5

FORMATS = {                      # duración por defecto, mínima y máxima (s)
    "short": (30.0, 10.0, 60.0),
    "horizontal": (75.0, 20.0, 300.0),
}

LAUGH = re.compile(r"\b(?:ja){2,}\w*|\b(?:ha){2,}\w*|\bje(?:je)+\b|\bxd+\b|risas?|\blaugh\w*|\blol\b|\blmao\b", re.I)
HYPE = re.compile(r"no puede ser|vamos|incre[ií]ble|madre m[ií]a|no manches|wow|brutal|[ée]pico|"
                  r"ganamos|gan[ée]\b|oh my god|no way|let'?s go|insane|what the|dios m[ií]o|qu[ée] fue eso", re.I)
CLIP_IT = re.compile(r"cl[ií]p(?:ea|éa|ealo|éalo|it|ear)|clip that|eso es clip|esto es clip", re.I)

Progress = Callable[[float, str], bool]          # (0..1, texto) -> False para cancelar


@dataclass
class Signals:
    """Señales del directo, una muestra cada STEP segundos."""
    duration: float
    db: "np.ndarray"
    motion: "np.ndarray"

    @property
    def n(self) -> int:
        return len(self.db)


@dataclass
class Highlight:
    start: float
    end: float
    peak: float
    score: float
    reasons: List[str] = field(default_factory=list)
    title: str = ""
    text: str = ""

    @property
    def duration(self) -> float:
        return self.end - self.start

    def as_dict(self) -> dict:
        return {"start": round(self.start, 2), "end": round(self.end, 2), "peak": round(self.peak, 2),
                "score": round(self.score, 2), "reasons": list(self.reasons), "title": self.title}


# --------------------------------------------------------------------------
# 1. Señales
# --------------------------------------------------------------------------

def _say(progress: Optional[Progress], f: float, text: str) -> None:
    if progress and progress(max(0.0, min(1.0, f)), text) is False:
        raise EditorError("Cancelado.")


def _threads() -> str:
    from .budget import current
    return str(current().analysis_threads)


def audio_levels(path: str, duration: float, progress: Optional[Progress] = None) -> "np.ndarray":
    """Nivel (dB RMS) cada STEP segundos, leyendo el audio a trozos (memoria constante aunque dure horas)."""
    cmd = [_bin("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", _threads(), "-i", path,
           "-vn", "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"]
    per = int(RATE * STEP)
    block = per * 4 * 240                                          # 2 minutos de audio por lectura
    out: List[float] = []
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **NO_WINDOW)
    rest = b""
    try:
        while True:
            data = proc.stdout.read(block)
            if not data:
                break
            data = rest + data
            usable = len(data) - len(data) % (per * 4)
            rest = data[usable:]
            x = np.frombuffer(data[:usable], np.float32).reshape(-1, per)
            rms = np.sqrt(np.mean(x.astype(np.float64) ** 2, axis=1))
            out.extend((20 * np.log10(np.maximum(rms, 1e-6))).tolist())
            _say(progress, 0.6 * min(1.0, len(out) * STEP / max(duration, 1e-6)), "Escuchando el directo…")
    except BaseException:
        proc.kill()
        raise
    finally:
        proc.stdout.close()
        proc.wait()
    if len(rest) >= per * 2:
        x = np.frombuffer(rest[:len(rest) - len(rest) % 4], np.float32)
        out.append(float(20 * np.log10(max(float(np.sqrt(np.mean(x.astype(np.float64) ** 2))), 1e-6))))
    return np.asarray(out, np.float32)


_PTS = re.compile(r"pts_time:\s*(-?[\d.]+)")


def keyframe_motion(path: str, duration: float, n: int, progress: Optional[Progress] = None) -> "np.ndarray":
    """Cuánto cambia la imagen entre fotogramas clave (0..1), llevado a la rejilla de STEP segundos."""
    w, h = 32, 18
    cmd = [_bin("ffmpeg"), "-hide_banner", "-nostdin", "-threads", _threads(), "-skip_frame", "nokey", "-i", path, "-an",
           "-vf", f"scale={w}:{h}:flags=area,format=gray,showinfo", "-fps_mode", "passthrough",
           "-f", "rawvideo", "-"]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, **NO_WINDOW)
        frames: List[bytes] = []
        try:
            while True:
                buf = proc.stdout.read(w * h)
                if len(buf) < w * h:
                    break
                frames.append(buf)
                if len(frames) % 200 == 0:
                    _say(progress, 0.6 + 0.3 * min(1.0, len(frames) * 2.0 / max(duration, 1e-6)),
                         "Mirando la imagen…")
        except BaseException:
            proc.kill()
            raise
        finally:
            proc.stdout.close()
            proc.wait()
        err.seek(0)
        times = [float(t) for t in _PTS.findall(err.read().decode("utf-8", "replace"))]
    grid = np.zeros(n, np.float32)
    k = min(len(frames), len(times))
    if k < 2:
        return grid
    img = np.frombuffer(b"".join(frames[:k]), np.uint8).reshape(k, h * w).astype(np.float32) / 255.0
    diff = np.concatenate([[0.0], np.mean(np.abs(np.diff(img, axis=0)), axis=1)])
    t = np.asarray(times[:k])
    idx = np.clip(np.searchsorted(t, np.arange(n) * STEP, side="right") - 1, 0, k - 1)
    # el cambio medido en un fotograma clave cuenta desde el anterior hasta él
    nxt = np.clip(idx + 1, 0, k - 1)
    return diff[nxt].astype(np.float32)


def analyze(path: str, progress: Optional[Progress] = None, video: bool = True) -> Signals:
    info = probe(path)
    if not info.has_audio and not info.has_video:
        raise EditorError("Este archivo no tiene ni audio ni video.")
    if np is None:
        raise EditorError("Falta numpy para Cat Clipper.")
    _say(progress, 0.0, "Escuchando el directo…")
    if info.has_audio:
        db = audio_levels(path, info.duration, progress)
    else:
        db = np.full(int(info.duration / STEP) + 1, -30.0, np.float32)
    motion = (keyframe_motion(path, info.duration, len(db), progress) if video and info.has_video
              else np.zeros(len(db), np.float32))
    _say(progress, 0.92, "Buscando los mejores momentos…")
    return Signals(info.duration, db, motion)


# --------------------------------------------------------------------------
# 2. Puntuación
# --------------------------------------------------------------------------

def _rolling(x: "np.ndarray", width: int, fn) -> "np.ndarray":
    """fn (mediana, percentil…) sobre una ventana centrada, calculada en bloques para que sea rápida en horas."""
    if len(x) == 0:
        return x
    stride = max(1, width // 12)                                   # muestreo de la ventana: de sobra para «lo normal»
    pad = width // 2
    xp = np.pad(x, (pad, pad), mode="edge")
    centers = np.arange(0, len(x), stride)
    vals = np.array([fn(xp[c:c + 2 * pad + 1:stride]) for c in centers], np.float32)
    return np.interp(np.arange(len(x)), centers, vals).astype(np.float32)


def baseline(db: "np.ndarray") -> "np.ndarray":
    """«Lo normal» en cada tramo del directo: mediana móvil de 2 minutos. Un silencio cuenta como SILENT_DB y no
    como -80 dB: así un estallido tras una pausa destaca, pero sin cifras absurdas."""
    return _rolling(np.maximum(db, SILENT_DB), int(BASELINE / STEP), np.median)


def score(sig: Signals) -> "np.ndarray":
    """Interés de cada instante (≥ 0)."""
    db = sig.db.astype(np.float32)
    base = baseline(db)
    dev = db - base
    spread = max(2.0, float(np.percentile(np.abs(dev[db > SILENT_DB]), 75)) if np.any(db > SILENT_DB) else 2.0)
    excite = np.clip(dev / spread, 0.0, 4.0)
    m = sig.motion
    if np.any(m > 0):
        med = float(np.median(m))
        mad = max(1e-3, float(np.median(np.abs(m - med))))
        motion = np.clip((m - med) / (3 * mad), 0.0, 3.0)
    else:
        motion = np.zeros_like(db)
    silent = (db < SILENT_DB).astype(np.float32)
    return np.maximum(0.0, excite + 0.35 * motion - 1.5 * silent).astype(np.float32)


def window_scores(s: "np.ndarray", n: int) -> "np.ndarray":
    """Nota de cada ventana de n muestras: sus mejores momentos (el 20 % más alto) y el interés sostenido."""
    if len(s) < n:
        return np.array([float(np.mean(s)) if len(s) else 0.0], np.float32)
    from numpy.lib.stride_tricks import sliding_window_view
    win = sliding_window_view(s, n)
    k = max(1, n // 5)
    top = np.mean(np.partition(win, n - k, axis=1)[:, n - k:], axis=1)
    return (0.6 * top + 0.4 * np.mean(win, axis=1)).astype(np.float32)


def _snap(db: "np.ndarray", t: float, before: float, after: float, lo: float, hi: float) -> float:
    """El momento más callado cerca de t (una pausa): ahí se corta."""
    a = max(lo, t - before)
    b = min(hi, t + after)
    i0, i1 = int(a / STEP), int(b / STEP) + 1
    if i1 - i0 < 2 or i0 >= len(db):
        return min(max(t, lo), hi)
    seg = db[i0:min(i1, len(db))]
    k = int(np.argmin(seg))
    return min(max((i0 + k) * STEP, lo), hi)


def place(sig: Signals, peak: float, length: float) -> Tuple[float, float]:
    """Ventana de `length` s con el pico hacia el 60 %, ajustada a pausas y dentro del archivo."""
    length = min(length, sig.duration)
    start = min(max(0.0, peak - PEAK_AT * length), max(0.0, sig.duration - length))
    start = _snap(sig.db, start, SNAP_BEFORE, 1.0, 0.0, max(0.0, peak - 2.0))
    end = start + length
    end = _snap(sig.db, end, 1.0, SNAP_AFTER, min(sig.duration, peak + 2.0), sig.duration)
    if end - start < 0.5 * length:                       # el ajuste no debe dejarlo a medias
        start, end = max(0.0, peak - PEAK_AT * length), min(sig.duration, peak + (1 - PEAK_AT) * length)
    return round(start, 2), round(end, 2)


def _reasons(sig: Signals, s: "np.ndarray", a: float, b: float) -> List[str]:
    i0, i1 = int(a / STEP), max(int(a / STEP) + 1, int(b / STEP))
    db = sig.db[i0:i1]
    out = []
    base = float(np.median(np.maximum(sig.db[max(0, i0 - 240):i1 + 240], SILENT_DB)))
    loud = float(np.max(db)) - base if len(db) else 0.0
    if loud >= 6:
        out.append(f"Pico de volumen (+{loud:.0f} dB sobre lo normal)")
    if len(db) and float(np.mean(db > base + 6)) > 0.25:
        out.append("Mucha emoción sostenida")
    m = sig.motion[i0:i1]
    if len(m) and np.any(sig.motion > 0) and float(np.mean(m)) > 1.5 * float(np.mean(sig.motion)):
        out.append("Mucho movimiento en pantalla")
    return out


def candidates(sig: Signals, length: float, count: int, min_gap: float = 5.0) -> List[Highlight]:
    """Las mejores ventanas, sin solaparse."""
    s = score(sig)
    n = max(2, int(length / STEP))
    ws = window_scores(s, n)
    order = np.argsort(-ws)
    taken: List[Highlight] = []
    for i in order:
        if len(taken) >= count:
            break
        if ws[i] <= 0.05 and taken:
            break
        i = int(i)
        seg = s[i:i + n]
        peak = (i + int(np.argmax(seg))) * STEP if len(seg) else i * STEP
        if any(h.start - min_gap < peak < h.end + min_gap for h in taken):
            continue
        a, b = place(sig, peak, length)
        if any(a < h.end + min_gap and b > h.start - min_gap for h in taken):
            continue
        taken.append(Highlight(a, b, round(peak, 2), float(ws[i]), _reasons(sig, s, a, b)))
    return taken


# --------------------------------------------------------------------------
# 3. Lo que se dice (opcional, Cat AI)
# --------------------------------------------------------------------------

def talk_bonus(text: str, keywords: Sequence[str] = ()) -> Tuple[float, List[str]]:
    """Cuánto suma lo que se dice en el clip, y por qué."""
    reasons, bonus = [], 0.0
    laughs = len(LAUGH.findall(text))
    if laughs:
        bonus += 0.3 * min(laughs, 3)
        reasons.append("Risas")
    excl = text.count("!") + text.count("¡")
    if excl >= 2:
        bonus += 0.1 * min(excl, 6)
        reasons.append("Exclamaciones")
    hype = len(HYPE.findall(text))
    if hype:
        bonus += 0.3 * min(hype, 3)
        reasons.append("Reacción fuerte")
    if CLIP_IT.search(text):
        bonus += 1.0
        reasons.append("Alguien pide el clip")
    found = [k for k in keywords if k and re.search(re.escape(k), text, re.I)]
    if found:
        bonus += 0.4 * min(len(found), 3)
        reasons.append("Palabras clave: " + ", ".join(found[:3]))
    return min(bonus, 2.0), reasons


def _title(text: str) -> str:
    text = " ".join(text.split())
    if not text:
        return ""
    best = max(re.split(r"(?<=[.!?¡¿])\s+", text), key=lambda s: (("!" in s) + ("?" in s), -abs(len(s) - 45)))
    best = best.strip(" .,")
    return (best[:57] + "…") if len(best) > 60 else best


def listen(path: str, highlights: List[Highlight], keywords: Sequence[str] = (), language: str = "auto",
           progress: Optional[Progress] = None) -> None:
    """Transcribe SOLO estos tramos con Cat AI y ajusta su nota, sus motivos y su título."""
    from . import transcribe
    if not transcribe.available():
        raise EditorError("Los modelos de voz de Cat AI no están instalados.")
    try:
        for k, h in enumerate(highlights):
            _say(progress, k / max(1, len(highlights)), f"Escuchando lo que se dice ({k + 1}/{len(highlights)})…")
            try:
                r = transcribe.transcribe(path, language, start=h.start, duration=h.duration)
            except EditorError as exc:
                if "Cancel" in str(exc):
                    raise
                continue
            h.text = " ".join(s.text for s in r.segments)
            bonus, why = talk_bonus(h.text, keywords)
            h.score += bonus
            h.reasons += [w for w in why if w not in h.reasons]
            h.title = _title(h.text)
    finally:
        transcribe.release()


# --------------------------------------------------------------------------
# Todo junto
# --------------------------------------------------------------------------

def find(path: str, fmt: str = "short", count: int = 8, length: Optional[float] = None, speech: bool = False,
         keywords: Sequence[str] = (), language: str = "auto", progress: Optional[Progress] = None,
         signals: Optional[Signals] = None) -> Tuple[List[Highlight], Signals]:
    """Los mejores momentos del directo, ordenados por nota (el mejor primero)."""
    default, lo, hi = FORMATS.get(fmt, FORMATS["short"])
    length = min(max(float(length or default), lo), hi)
    count = max(1, min(int(count), 50))
    sig = signals or analyze(path, (lambda f, t: progress(0.85 * f, t)) if (progress and speech) else progress)
    if sig.duration < length * 1.2:
        length = max(lo, sig.duration * 0.8)
    pool = candidates(sig, length, count * 2 if speech else count)
    if speech and pool:
        listen(path, pool, keywords, language,
               (lambda f, t: progress(0.85 + 0.15 * f, t)) if progress else None)
        pool.sort(key=lambda h: -h.score)
    best = pool[:count]
    for k, h in enumerate(best):
        if not h.title:
            h.title = f"Momento {k + 1}"
        if not h.reasons:
            h.reasons = ["Interés por encima de lo normal"]
    _say(progress, 1.0, "Listo")
    return best, sig


def fmt_time(t: float) -> str:
    t = int(round(t))
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def clip_name(source: str, k: int, h: Highlight, fmt: str) -> str:
    base = os.path.splitext(os.path.basename(source))[0]
    title = re.sub(r"[^\w\- ]+", "", h.title, flags=re.UNICODE).strip()[:40] or f"momento {k}"
    tag = "short" if fmt == "short" else "horizontal"
    return f"{base} - {k:02d} {title} ({tag}).mp4"
