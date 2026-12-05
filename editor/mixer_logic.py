"""
Mezclador de pistas de audio y medidores (SIN Qt).

* Faders: posición 0..1000 ↔ ganancia (−60 dB … +6 dB; la posición 0 es silencio). 1,0 = 0 dB.
* Medidores: se calculan con los picos de la forma de onda de cada clip en el cabezal, multiplicados por el volumen del clip
  (con su animación y sus fundidos), el fader y el panorama de la pista y el volumen general: lo mismo que oirás al exportar.
"""
from __future__ import annotations

import math
from typing import Callable, Dict, List, Optional, Tuple

from pyedit import motion
from pyedit.project import EPS, Project, TClip

FADER_MAX = 1000
DB_MIN, DB_MAX = -60.0, 6.0
METER_FLOOR_DB = -60.0


def gain_to_db(gain: float) -> float:
    return DB_MIN - 40.0 if gain <= 1e-6 else 20.0 * math.log10(gain)


def db_to_gain(db: float) -> float:
    return 0.0 if db <= DB_MIN else 10.0 ** (db / 20.0)


def fader_to_gain(pos: int) -> float:
    pos = max(0, min(FADER_MAX, int(pos)))
    return 0.0 if pos == 0 else db_to_gain(DB_MIN + pos / FADER_MAX * (DB_MAX - DB_MIN))


def gain_to_fader(gain: float) -> int:
    if gain <= 1e-6:
        return 0
    db = max(DB_MIN, min(DB_MAX, gain_to_db(gain)))
    return max(1, int(round((db - DB_MIN) / (DB_MAX - DB_MIN) * FADER_MAX)))


def db_text(gain: float) -> str:
    return "−∞ dB" if gain <= 1e-6 else f"{gain_to_db(gain):+.1f} dB".replace("-", "−")


def meter_fraction(level: float) -> float:
    """Nivel lineal (1 = 0 dBFS) → 0..1 de la altura de la barra (−60 dB abajo, 0 dB casi arriba, +6 dB arriba del todo)."""
    if level <= 1e-6:
        return 0.0
    db = max(METER_FLOOR_DB, min(DB_MAX, 20.0 * math.log10(level)))
    return (db - METER_FLOOR_DB) / (DB_MAX - METER_FLOOR_DB)


def _pan_gains(pan: float) -> Tuple[float, float]:
    pan = max(-1.0, min(1.0, pan))
    return min(1.0, 1.0 - pan), min(1.0, 1.0 + pan)


def _fade_factor(c: TClip, tl: float) -> float:
    f = 1.0
    if c.fade_in > 0 and tl < c.fade_in:
        f *= max(tl, 0.0) / c.fade_in
    if c.fade_out > 0 and c.duration - tl < c.fade_out:
        f *= max(c.duration - tl, 0.0) / c.fade_out
    return f


def clip_level(c: TClip, peaks: Optional[List[float]], t: float, pps: int, window: float = 0.1) -> float:
    """Pico lineal del clip alrededor de t (ya con su volumen y fundidos). 0 si no hay picos todavía."""
    if not peaks:
        return 0.0
    tl = t - c.start
    src = c.src_in + tl * c.speed
    i0 = max(0, int(src * pps))
    i1 = min(len(peaks), max(i0 + 1, int((src + window * c.speed) * pps) + 1))
    if i0 >= len(peaks):
        return 0.0
    peak = max(peaks[i0:i1])
    vol = motion.value_at(c, "volume", tl) if motion.is_animated(c, "volume") else c.volume
    return peak * vol * _fade_factor(c, tl)


def levels_at(project: Project, peaks_of: Callable[[str], Optional[List[float]]], t: float, pps: int = 20
              ) -> Tuple[Dict[int, Tuple[float, float]], Tuple[float, float]]:
    """({pista: (izq, der)}, (izq, der) del master) lineales en el instante t."""
    per_track: Dict[int, List[float]] = {}
    for c in project.clips:
        if c.kind != "audio" or not c.enabled or not project.track_active(c.track):
            continue
        if not (c.start - EPS <= t < c.end - EPS):
            continue
        lvl = clip_level(c, peaks_of(c.path), t, pps)
        acc = per_track.setdefault(c.track, [0.0, 0.0])
        acc[0] += lvl
        acc[1] += lvl
    tracks: Dict[int, Tuple[float, float]] = {}
    ml = mr = 0.0
    for idx, (l, r) in per_track.items():
        tr = project.tracks[idx]
        pl, pr = _pan_gains(tr.pan)
        l, r = l * tr.volume * pl, r * tr.volume * pr
        tracks[idx] = (l, r)
        ml, mr = ml + l, mr + r
    return tracks, (ml * project.master_volume, mr * project.master_volume)


class PeakHold:
    """Retención del pico y caída suave de una barra (se llama una vez por refresco)."""

    def __init__(self, fall_per_tick: float = 0.04, hold_ticks: int = 20):
        self.value = 0.0
        self.peak = 0.0
        self._hold = 0
        self.fall, self.hold_ticks = fall_per_tick, hold_ticks

    def update(self, fraction: float) -> Tuple[float, float]:
        fraction = max(0.0, min(1.0, fraction))
        self.value = fraction if fraction >= self.value else max(fraction, self.value - self.fall)
        if fraction >= self.peak:
            self.peak, self._hold = fraction, self.hold_ticks
        elif self._hold > 0:
            self._hold -= 1
        else:
            self.peak = max(fraction, self.peak - self.fall / 2)
        return self.value, self.peak

    @property
    def clipping(self) -> bool:
        return self.peak >= meter_fraction(1.0) - 1e-9
