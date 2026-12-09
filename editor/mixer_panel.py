"""Mezclador de pistas de audio y medidores (Qt). Los faders, el panorama, silenciar y solo cambian el audio exportado de verdad."""
from __future__ import annotations

from typing import Dict, Optional

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget)

from pyedit.media import PEAKS_PER_SECOND, MediaCache

from . import mixer_logic as ml
from .controller import Controller


class MeterBar(QWidget):
    """Medidor estéreo vertical con retención de pico (verde → amarillo → rojo)."""

    def __init__(self, parent=None, width: int = 22):
        super().__init__(parent)
        self.setMinimumWidth(width)
        self.setMaximumWidth(width + 6)
        self.setMinimumHeight(60)
        self.holds = [ml.PeakHold(), ml.PeakHold()]

    def set_levels(self, left: float, right: float) -> None:
        for h, lvl in zip(self.holds, (left, right)):
            h.update(ml.meter_fraction(lvl))
        self.update()

    def reset(self) -> None:
        self.holds = [ml.PeakHold(), ml.PeakHold()]
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#111114"))
        grad = QLinearGradient(0, h, 0, 0)
        grad.setColorAt(0.0, QColor("#22c55e"))
        grad.setColorAt(0.72, QColor("#22c55e"))
        grad.setColorAt(0.86, QColor("#facc15"))
        grad.setColorAt(1.0, QColor("#ef4444"))
        bw = (w - 6) / 2.0
        for i, hold in enumerate(self.holds):
            x = 2 + i * (bw + 2)
            top = h * (1.0 - hold.value)
            p.fillRect(QRectF(x, top, bw, h - top), grad)
            p.fillRect(QRectF(x, h * (1.0 - hold.peak), bw, 2), QColor("#ef4444") if hold.clipping else QColor("#e5e7eb"))
        p.setPen(QColor(255, 255, 255, 60))
        for db in SCALE_DB:
            y = scale_y(db, h)
            p.drawLine(0, int(y), w, int(y))
        p.end()


SCALE_DB = (0, -6, -12, -24, -48)


def scale_y(db: float, height: int) -> float:
    """Altura (px desde arriba) de la raya de `db` en un medidor de `height` px: la usan la barra y su escala."""
    return height * (1.0 - ml.meter_fraction(10.0 ** (db / 20.0)))


class MeterScale(QWidget):
    """Los números de la escala en dB, cada uno a la altura exacta de su raya en el medidor de al lado."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(26)
        self.setMinimumHeight(60)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setPen(QColor(255, 255, 255, 140))
        font = p.font()
        if font.pointSizeF() > 0:
            font.setPointSizeF(max(6.5, font.pointSizeF() - 1.0))
            p.setFont(font)
        fm = p.fontMetrics()
        h = self.height()
        for db in SCALE_DB:
            y = scale_y(db, h)
            text = "0" if db == 0 else f"−{abs(db)}"
            top = min(max(0.0, y - fm.height() / 2.0), h - fm.height())
            p.drawText(QRectF(2, top, self.width() - 2, fm.height()),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        p.end()


class Strip(QFrame):
    """Una pista: nombre, M/S, panorama, fader con lectura en dB y medidor."""

    def __init__(self, mixer: "MixerPanel", index: Optional[int], name: str):
        super().__init__()
        self.mixer, self.index = mixer, index          # index None = general (master)
        self.setObjectName("MixerStrip")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setFixedWidth(84)
        self.title = QLabel(name)
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_m = QPushButton("M")
        self.btn_s = QPushButton("S")
        for b, tip in ((self.btn_m, "Silenciar la pista (no suena ni se exporta)"),
                       (self.btn_s, "Solo: únicamente suenan las pistas con solo")):
            b.setObjectName("MixerToggle")
            b.setCheckable(True)
            b.setFixedWidth(28)
            b.setToolTip(tip)
        self.pan = QSlider(Qt.Orientation.Horizontal)
        self.pan.setRange(-100, 100)
        self.pan.setToolTip("Panorama: −100 izquierda · 0 centro · +100 derecha (doble clic = centro)")
        self.fader = QSlider(Qt.Orientation.Vertical)
        self.fader.setRange(0, ml.FADER_MAX)
        self.fader.setToolTip("Volumen de la pista (0 dB = sin cambio; doble clic = 0 dB)")
        self.readout = QLabel("+0.0 dB")
        self.readout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.readout.setObjectName("Hint")
        self.meter = MeterBar()
        ms = QHBoxLayout()
        ms.setContentsMargins(0, 0, 0, 0)
        if index is not None:
            ms.addWidget(self.btn_m)
            ms.addWidget(self.btn_s)
        mid = QHBoxLayout()
        mid.addWidget(self.fader, 1, Qt.AlignmentFlag.AlignHCenter)
        mid.addWidget(self.meter)
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.addWidget(self.title)
        root.addLayout(ms)
        if index is not None:
            root.addWidget(self.pan)
        root.addLayout(mid, 1)
        root.addWidget(self.readout)
        self.fader.sliderPressed.connect(lambda: setattr(self, "_token", mixer.c.begin_drag()))
        self.fader.valueChanged.connect(self._fader_moved)
        self.fader.sliderReleased.connect(self._end_drag)
        self.pan.sliderPressed.connect(lambda: setattr(self, "_token", mixer.c.begin_drag()))
        self.pan.valueChanged.connect(self._pan_moved)
        self.pan.sliderReleased.connect(self._end_drag)
        self.btn_m.clicked.connect(lambda checked=False: mixer.c.toggle_track(self.index, "enabled"))
        self.btn_s.clicked.connect(lambda checked=False: mixer.c.toggle_track(self.index, "solo"))
        self._token: Optional[str] = None
        self._busy = False

    def _fader_moved(self, pos: int) -> None:
        if self._busy:
            return
        gain = ml.fader_to_gain(pos)
        self.readout.setText(ml.db_text(gain))
        self._apply(lambda p: self._set_gain(p, gain))

    def _pan_moved(self, pos: int) -> None:
        if self._busy:
            return
        self._apply(lambda p: setattr(p.tracks[self.index], "pan", pos / 100.0))

    def _set_gain(self, p, gain: float) -> None:
        if self.index is None:
            p.master_volume = max(0.0, min(gain, 4.0))
        else:
            p.tracks[self.index].volume = max(0.0, min(gain, 4.0))

    def _apply(self, fn) -> None:
        c = self.mixer.c
        if self._token is not None:                          # arrastrando: cambio en vivo, un solo paso al soltar
            c.apply_drag(self._token, fn)
        else:                                                # teclado o rueda: un paso por cambio
            with c.transaction("Mezclador de pistas"):
                fn(c.project)

    def _end_drag(self) -> None:
        token, self._token = self._token, None
        if token is not None:
            self.mixer.c.end_drag(token, "Mezclador de pistas")

    def update_from(self, project) -> None:
        self._busy = True
        if self.index is None:
            gain = project.master_volume
        else:
            tr = project.tracks[self.index]
            gain = tr.volume
            self.pan.setValue(int(round(tr.pan * 100)))
            self.btn_m.setChecked(not tr.enabled)
            self.btn_s.setChecked(tr.solo)
        if self._token is None:
            self.fader.setValue(ml.gain_to_fader(gain))
        self.readout.setText(ml.db_text(gain))
        self._busy = False


class MixerPanel(QWidget):
    """Mezclador de pistas de audio (una tira por pista de audio + general) y sus medidores."""

    def __init__(self, controller: Controller, cache: MediaCache, parent=None):
        super().__init__(parent)
        self.c = controller
        self.cache = cache
        self.strips: Dict[int, Strip] = {}
        self.master = Strip(self, None, "General")
        self._sig = None
        self.host = QWidget()
        self.row = QHBoxLayout(self.host)
        self.row.setContentsMargins(4, 4, 4, 4)
        self.row.setSpacing(4)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(self.host)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(area)
        controller.subscribe(self._on_event)
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self.rebuild()

    def _on_event(self, event: str) -> None:
        if event == "project":
            self.refresh()

    def rebuild(self) -> None:
        p = self.c.project
        idx = p.track_indices("audio")
        for s in list(self.strips.values()):
            self.row.removeWidget(s)
            s.setParent(None)
            s.deleteLater()
        self.row.removeWidget(self.master)
        self.strips = {}
        for i in idx:
            s = Strip(self, i, p.tracks[i].name)
            self.strips[i] = s
            self.row.addWidget(s)
        self.row.addStretch(1)
        self.row.addWidget(self.master)
        self._sig = tuple((i, p.tracks[i].name) for i in idx)
        self.refresh()

    def refresh(self) -> None:
        p = self.c.project
        sig = tuple((i, p.tracks[i].name) for i in p.track_indices("audio"))
        if sig != self._sig:
            self.rebuild()
            return
        for s in self.strips.values():
            s.update_from(p)
        self.master.update_from(p)

    def _tick(self) -> None:
        if not self.isVisible():
            return
        tracks, master = ml.levels_at(self.c.project, self.cache.peaks, self.c.playhead, PEAKS_PER_SECOND)
        for i, s in self.strips.items():
            l, r = tracks.get(i, (0.0, 0.0))
            s.meter.set_levels(l, r)
        self.master.meter.set_levels(*master)


class MetersPanel(QWidget):
    """Medidores de audio del general (estrecho, junto a la secuencia)."""

    def __init__(self, controller: Controller, cache: MediaCache, parent=None):
        super().__init__(parent)
        self.c, self.cache = controller, cache
        self.meter = MeterBar(width=34)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(self.meter)
        lay.setSpacing(2)
        self.scale = MeterScale()
        lay.addWidget(self.scale)
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self) -> None:
        if self.isVisible():
            _t, master = ml.levels_at(self.c.project, self.cache.peaks, self.c.playhead, PEAKS_PER_SECOND)
            self.meter.set_levels(*master)
