"""
Monitores (Qt): el de ORIGEN (visor de archivos, con marcas de entrada/salida e
Insertar/Sobrescribir) y el de PROGRAMA (la secuencia, con reloj propio).

La lógica de qué mostrar/sonar en cada instante está en playback_logic / sync_logic (sin Qt).
La vista previa es aproximada: la exportación con FFmpeg es la que manda.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPalette, QPen, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QMenu, QPushButton, QSlider, QToolButton,
                               QVBoxLayout, QWidget)

from pyedit import motion, probe
from pyedit.media import MediaCache
from pyedit.project import is_audio_file, is_image
from pyedit.srt import load_srt

from .controller import Controller
from .drag_logic import GRAB_HOLD_MS, DragPayload, GrabDetector, available_modes
from .drag_widgets import DragHandle, start_drag
from . import motion_preview, preview_logic
from .icons import apply_icon
from .playback_logic import frame_at
from . import transform_handles as th
from .motion_canvas import MotionCanvas
from .strip_widget import MediaStrip
from .transform_overlay import TransformOverlay
from .eyedropper_overlay import EyedropperOverlay
from . import fx_logic
from .studio_state import (SourceMarks, Settings, UserLists, cycle_mode, edit_points, fmt_time_ms,
                           next_edit, next_index, previous_edit, previous_index)
from .sync_logic import (PlayClock, fit_rect, needs_seek, overlay_origin, playback_window,
                         qt_color_name, scaled_font_px, to_ms)
from .timeline_logic import fmt_tc
from . import monitor_logic as ml
from pyedit.framesrv import PREROLL_FRAMES, PREROLL_TIMEOUT_S, FrameServer, preview_scale
from .monitor_widgets import FramePane, SafeMarginsOverlay, TimecodeField


# --------------------------------------------------------------------------
# Utilidades
# --------------------------------------------------------------------------

def capture_stage(stage: "Stage") -> Optional[QImage]:
    """Fotograma actual del monitor. Pide el cuadro al reproductor (no sale negro) y, si no se puede, copia el widget."""
    if stage.frame_visible():
        return stage.pane.image().copy()
    try:
        if stage.video.isVisible():
            frame = stage.video.videoSink().videoFrame()
            if frame.isValid():
                img = frame.toImage()
                if not img.isNull():
                    return img
    except Exception:                                    # noqa: BLE001 - según el backend puede no existir
        logging.exception("No pude leer el cuadro del reproductor; copio el widget.")
    pm = stage.grab()
    return None if pm.isNull() else pm.toImage()


def save_capture(img: QImage, folder: str, prefix: str = "quimera_shot") -> str:
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{prefix}_{os.urandom(4).hex()}.png")
    if not img.save(path, "PNG"):
        raise OSError(f"No pude guardar la captura en {path}")
    return path


class Stage(QWidget):
    """Pantalla del monitor: fondo negro, video, imagen fija, textos superpuestos y subtítulo."""

    toggle_fullscreen = Signal()
    exit_fullscreen = Signal()
    toggle_play = Signal()
    grab_requested = Signal()           # clic mantenido + movimiento: «agarrar» el medio (video + audio) para arrastrarlo

    def __init__(self, letterbox: bool, parent=None):
        super().__init__(parent)
        self.setObjectName("Stage")
        self.grab_enabled = False                  # solo el monitor de origen lo activa
        self._grab = GrabDetector()
        self._grab_timer = QTimer(self)
        self._grab_timer.setSingleShot(True)
        self._grab_timer.setInterval(GRAB_HOLD_MS)
        self._grab_timer.timeout.connect(self._grab_armed)
        self.letterbox = letterbox                 # True: encuadra con la proporción del proyecto
        self._proj: Tuple[int, int] = (1920, 1080)
        self.setMinimumSize(280, 158)
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor("#000000"))
        self.setPalette(pal)
        self.setAutoFillBackground(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.video = QVideoWidget(self)
        self.image = QLabel(self)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setStyleSheet("background-color: #000000;")
        self.image.hide()
        self.splash = QLabel(self)
        self.splash.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.splash.setWordWrap(True)
        self.splash.setStyleSheet("background-color: #070709; color: #a1a1aa; font-size: 15px;")
        self.splash.hide()
        self.caption = QLabel(self)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption.setWordWrap(True)
        self.caption.setTextFormat(Qt.TextFormat.PlainText)
        self.caption.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.caption.setStyleSheet("color: #ffffff; background-color: rgba(0, 0, 0, 190); font-size: 16px; "
                                   "font-weight: bold; border-radius: 4px; padding: 4px;")
        self.caption.hide()

        self.still = QLabel(self)                  # fotograma exacto de la exportación (Controles del clip, en pausa)
        self.still.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.still.setStyleSheet("background-color: #000000;")
        self.still.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.still.hide()
        self.canvas = MotionCanvas(self)           # clips con movimiento: se pintan recortados al encuadre
        self._canvas_on = False
        try:
            self.video.videoSink().videoFrameChanged.connect(self.canvas.on_frame)
        except Exception:                                                        # noqa: BLE001
            logging.exception("No pude conectar el lienzo de movimiento al video")
        self._top: Optional[QWidget] = None                                      # capa de controles directos
        self.safe = SafeMarginsOverlay(self)                                     # márgenes seguros (opcional)
        self.pane = FramePane(self)                                              # superficie única de fotogramas compuestos

        self._overlays: List[QLabel] = []
        self._texts: list = []
        self._overlay_key = None
        self._image_path: Optional[str] = None
        self._pixmaps: Dict[str, QPixmap] = {}

    # ---- geometría ---------------------------------------------------------------

    def frame_rect(self) -> QRect:
        if not self.letterbox:
            return self.rect()
        x, y, w, h = fit_rect(self._proj[0], self._proj[1], self.width(), self.height())
        return QRect(int(x), int(y), max(1, int(w)), max(1, int(h)))

    def set_project_size(self, width: int, height: int) -> None:
        if (width, height) != self._proj:
            self._proj = (width, height)
            self._relayout()

    def resizeEvent(self, event) -> None:
        self._relayout()
        super().resizeEvent(event)

    def set_canvas(self, params: Optional[th.PaintParams], opacity: float = 1.0, static: Optional[QImage] = None) -> None:
        """Pinta el clip con movimiento en el lienzo (params) o vuelve al visor normal (None)."""
        on = params is not None
        self.canvas.set_static_image(static)
        if on:
            self.canvas.set_params(params, self.frame_rect(), opacity)
        if on != self._canvas_on:
            self._canvas_on = on
            if on:
                self.video.hide()
                self.image.hide()
                self.canvas.setGeometry(self.rect())
                self.canvas.show()
                self.canvas.lower()
            else:
                self.canvas.hide()
        elif on:
            self.canvas.setGeometry(self.rect())

    @property
    def canvas_on(self) -> bool:
        return self._canvas_on

    def show_still(self, png: bytes) -> bool:
        pm = QPixmap()
        if not pm.loadFromData(png):
            return False
        r = self.frame_rect()
        self.still.setGeometry(r)
        self.still.setPixmap(pm.scaled(r.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation))
        self.video.hide()
        self.image.hide()
        self.canvas.hide()
        for lab in self._overlays:                  # los textos ya vienen dibujados en el fotograma exacto
            lab.hide()
        self.still.show()
        self.still.raise_()
        if self._top is not None:
            self._top.raise_()
        return True

    def hide_still(self) -> None:
        if self.still.isVisible():
            self.still.hide()
            if self._canvas_on:
                self.canvas.show()
                self.canvas.lower()
            self._overlay_key = None
            self._place_overlays()

    def show_frame(self, data: bytes, w: int, h: int) -> None:
        """Pinta un fotograma compuesto (rgb24) encima de las capas clásicas, que quedan ocultas."""
        self.pane.setGeometry(self.frame_rect())
        self.pane.set_frame(data, w, h)
        if not self.pane.isVisible():
            self.video.hide()
            self.image.hide()
            self.canvas.hide()
            self.still.hide()
            for lab in self._overlays:
                lab.hide()
            self.pane.show()
        self.pane.raise_()
        self.safe.raise_()
        if self._top is not None:
            self._top.raise_()

    def hide_frame(self) -> None:
        if self.pane.isVisible():
            self.pane.hide()
            if self._canvas_on:
                self.canvas.show()
                self.canvas.lower()
            self._overlay_key = None
            self._place_overlays()

    def frame_visible(self) -> bool:
        return self.pane.isVisible() and self.pane.has_image()

    def set_safe_margins(self, on: bool) -> None:
        self.safe.setVisible(bool(on))
        if on:
            self.safe.raise_()
            if self._top is not None:
                self._top.raise_()

    def set_top_widget(self, widget: QWidget) -> None:
        self._top = widget
        widget.setGeometry(self.rect())
        widget.raise_()

    def _relayout(self) -> None:
        r = self.frame_rect()
        self.video.setGeometry(r)
        self.image.setGeometry(r)
        self.still.setGeometry(r)
        self.pane.setGeometry(r)
        if self._canvas_on:
            self.canvas.setGeometry(self.rect())
        self.splash.setGeometry(self.rect())
        if self._top is not None:
            self._top.setGeometry(self.rect())
        self.safe.setGeometry(self.rect())
        self.safe.set_frame_rect(r.x(), r.y(), r.width(), r.height())
        self.safe.raise_()
        if self._top is not None:
            self._top.raise_()
        self._apply_image()
        self._overlay_key = None
        self._place_overlays()
        self._place_caption()

    # ---- qué se ve ----------------------------------------------------------------

    def show_video(self) -> None:
        if not self.still.isVisible() and not self._canvas_on:
            self.video.show()
        self.image.hide()
        self.splash.hide()

    def show_black(self) -> None:
        self.video.hide()
        self.image.hide()
        self.splash.hide()

    def show_splash(self, text: str) -> None:
        self.video.hide()
        self.image.hide()
        self.splash.setText(text)
        self.splash.show()

    def show_image(self, path: str) -> None:
        self._image_path = path
        self.video.hide()
        self.splash.hide()
        if not self.still.isVisible() and not self._canvas_on:
            self.image.show()
        self._apply_image()

    def _apply_image(self) -> None:
        path = self._image_path
        if not path or not self.image.isVisible():
            return
        pm = self._pixmaps.get(path)
        if pm is None:
            pm = QPixmap(path)
            if len(self._pixmaps) > 8:
                self._pixmaps.clear()
            self._pixmaps[path] = pm
        if pm.isNull():
            self.image.setText("No se pudo abrir la imagen")
            return
        self.image.setPixmap(pm.scaled(self.image.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation))

    # ---- textos superpuestos (clips de texto de la secuencia) -------------------------

    def set_texts(self, clips: list, proj_w: int, proj_h: int) -> None:
        self._texts = list(clips)
        self._proj = (proj_w, proj_h)
        self._place_overlays()

    def _place_overlays(self) -> None:
        if self.still.isVisible():
            return
        r = self.frame_rect()
        key = (tuple((c.id, c.text, c.size, c.color, c.position, c.box) for c in self._texts),
               r.x(), r.y(), r.width(), r.height(), self._proj)
        if key == self._overlay_key:
            return
        self._overlay_key = key
        while len(self._overlays) < len(self._texts):
            lab = QLabel(self)
            lab.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lab.setTextFormat(Qt.TextFormat.PlainText)
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._overlays.append(lab)
        for i, lab in enumerate(self._overlays):
            if i >= len(self._texts):
                lab.hide()
                continue
            c = self._texts[i]
            px = scaled_font_px(c.size, self._proj[1], r.height())
            bg = "rgba(0, 0, 0, 128)" if c.box else "transparent"
            lab.setStyleSheet(f"color: {qt_color_name(c.color)}; background-color: {bg}; "
                              f"font-size: {px}px; font-weight: bold; padding: {max(2, px // 4)}px;")
            lab.setText(c.text)
            lab.adjustSize()
            x, y = overlay_origin(c.position, r.width(), r.height(), lab.width(), lab.height())
            lab.move(int(r.x() + x), int(r.y() + y))
            lab.show()
            lab.raise_()

    # ---- subtítulo del monitor de origen ------------------------------------------------

    def set_caption(self, text: str) -> None:
        if not text:
            self.caption.hide()
            return
        if self.caption.text() != text:
            self.caption.setText(text)
        self._place_caption()
        self.caption.show()
        self.caption.raise_()

    def _place_caption(self) -> None:
        if not self.caption.text():
            return
        self.caption.setFixedWidth(max(100, int(self.width() * 0.8)))
        self.caption.adjustSize()
        x, y = overlay_origin("bottom", self.width(), self.height(), self.caption.width(), self.caption.height())
        self.caption.move(int(x), int(y))

    # ---- teclado / ratón ---------------------------------------------------------------------

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key.Key_F, Qt.Key.Key_F11):
            self.toggle_fullscreen.emit()
        elif e.key() == Qt.Key.Key_Escape:
            self.exit_fullscreen.emit()
        elif e.key() == Qt.Key.Key_Space:
            self.toggle_play.emit()
        else:
            super().keyPressEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:
        self.toggle_fullscreen.emit()

    # ---- agarre: mantener el clic y arrastrar lleva video + audio a la línea de tiempo ------------------------

    @staticmethod
    def _now_ms() -> float:
        return time.monotonic() * 1000.0

    def mousePressEvent(self, e) -> None:
        if self.grab_enabled and e.button() == Qt.MouseButton.LeftButton:
            self._grab.press(e.position().x(), e.position().y(), self._now_ms())
            self._grab_timer.start()
        super().mousePressEvent(e)

    def _grab_armed(self) -> None:
        if self._grab.tick(self._now_ms() + 1):
            self.setCursor(Qt.CursorShape.ClosedHandCursor)       # listo: ahora arrastra

    def mouseMoveEvent(self, e) -> None:
        if self.grab_enabled and self._grab.move(e.position().x(), e.position().y(), self._now_ms()):
            self._grab_timer.stop()
            self.unsetCursor()
            self.grab_requested.emit()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        self._grab_timer.stop()
        self._grab.release()
        self.unsetCursor()
        super().mouseReleaseEvent(e)


class MonitorBase(QWidget):
    """Lo común de los dos monitores: título, escenario y pantalla completa."""

    def __init__(self, title: str, letterbox: bool, parent=None):
        super().__init__(parent)
        self._fs = False
        self._stage_index = 1
        self.title_label = QLabel(title)
        self.title_label.setObjectName("MonitorTitle")
        self.stage = Stage(letterbox)
        self.stage.toggle_fullscreen.connect(self.toggle_fullscreen)
        self.stage.exit_fullscreen.connect(self.exit_fullscreen)
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(0, 0, 0, 0)
        self.root.setSpacing(0)
        self.root.addWidget(self.title_label)
        self.root.addWidget(self.stage, 1)

    def toggle_fullscreen(self) -> None:
        if not self._fs:
            self._stage_index = self.root.indexOf(self.stage)
            self.root.removeWidget(self.stage)
            self.stage.setParent(None)
            self.stage.showFullScreen()
            self.stage.setFocus()
            self._fs = True
        else:
            self.exit_fullscreen()

    def exit_fullscreen(self) -> None:
        if not self._fs:
            return
        self.stage.showNormal()
        self.stage.setParent(self)
        self.root.insertWidget(self._stage_index, self.stage, 1)
        self.stage.show()
        self._fs = False


def _button(text: str, tip: str, slot, object_name: str = "", icon_name: str = "") -> QPushButton:
    b = QPushButton(text)
    if icon_name:
        apply_icon(b, icon_name, text, 22 if object_name == "PlayButton" else 18)
    b.setToolTip(tip)
    if object_name:
        b.setObjectName(object_name)
    b.clicked.connect(lambda checked=False: slot())
    return b


# --------------------------------------------------------------------------
# Reproducción de la secuencia
# --------------------------------------------------------------------------

class PlaybackEngine(QObject):
    """Mueve el cabezal con un reloj propio. Los reproductores se ajustan a él (ProgramMonitor).

    `rate` es la velocidad con signo: 1 = normal, 2/4/8 = adelante rápido (L, L, L), -1/-2/-4/-8 = hacia atrás (J, J, J).
    """

    state_changed = Signal(bool)
    rate_changed = Signal(float)
    SHUTTLE_STEPS = (1.0, 2.0, 4.0, 8.0)

    def __init__(self, controller: Controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self.clock = PlayClock()
        self.playing = False
        self.rate = 1.0
        self.loop = False                      # repetir lo marcado con I/O (o toda la secuencia)
        self._own_update = False
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        controller.subscribe(self._on_event)

    def _on_event(self, event: str) -> None:
        if event == "playhead" and self.playing and not self._own_update:
            self.clock.seek(self.c.playhead)              # el usuario movió el cabezal mientras sonaba
        elif event == "project" and self.playing and self.c.project.duration <= self.c.playhead:
            self.pause()

    def _set_rate(self, rate: float) -> None:
        self.rate = rate
        self.clock.rate = rate
        self.rate_changed.emit(rate)

    def play(self, rate: float = 1.0) -> None:
        if self.playing:
            return
        if rate < 0:
            start = min(self.c.playhead, self.c.project.duration)
            if start <= 1e-6:
                return                                    # ya está al principio: nada que rebobinar
        else:
            window = playback_window(self.c.project.duration, self.c.playhead)
            if window is None:
                return
            start, _ = window
            if abs(start - self.c.playhead) > 1e-6:
                self.c.set_playhead(start)
        self._set_rate(rate)
        self.clock.start(start)
        self.playing = True
        self.timer.start()
        self.state_changed.emit(True)

    def pause(self) -> None:
        if not self.playing:
            return
        self.timer.stop()
        self.clock.stop()
        self.playing = False
        self._set_rate(1.0)
        self.state_changed.emit(False)

    def toggle(self) -> None:
        self.pause() if self.playing else self.play()

    def shuttle(self, direction: int) -> None:
        """L (direction=1) / J (direction=-1): empieza a velocidad normal; cada pulsación igual la duplica (hasta 8×)."""
        direction = 1 if direction > 0 else -1
        if self.playing and (self.rate > 0) == (direction > 0):
            idx = self.SHUTTLE_STEPS.index(abs(self.rate)) if abs(self.rate) in self.SHUTTLE_STEPS else 0
            new = direction * self.SHUTTLE_STEPS[min(idx + 1, len(self.SHUTTLE_STEPS) - 1)]
            self.clock.seek(self.c.playhead)
            self._set_rate(new)
            self.state_changed.emit(True)                 # que los monitores reajusten su velocidad
        else:
            self.pause()
            self.play(float(direction))

    def _tick(self) -> None:
        t = self.clock.now()
        end = self.c.project.duration
        self._own_update = True
        try:
            if self.loop:
                a, b = ml.loop_range(end, self.c.project.seq_in, self.c.project.seq_out)
                if self.rate > 0 and t >= b:
                    self.clock.seek(a)
                    self.c.set_playhead(a)
                    return
                if self.rate < 0 and t <= a:
                    self.clock.seek(b)
                    self.c.set_playhead(b)
                    return
            if self.rate < 0 and t <= 0.0:
                self.c.set_playhead(0.0)
                self.pause()
            elif t >= end:
                self.c.set_playhead(end)
                self.pause()
            else:
                self.c.set_playhead(t)
        finally:
            self._own_update = False


class ProgramMonitor(MonitorBase):
    """Muestra la secuencia en el instante del cabezal: video de arriba, textos y todo el audio."""

    status = Signal(str)
    proxy_toggled = Signal(bool)
    still_ready = Signal(int, object)          # (número de pedido, PNG): el fotograma exacto llegó desde el hilo de trabajo
    color_picked = Signal(str, str, str)       # gotero: id del clip, id de la clave (o ""), color #rrggbb
    eyedropper_finished = Signal()
    _eye_result = Signal(str, str, object)
    frames_arrived = Signal()                  # el servidor de fotogramas entregó uno (llega desde un hilo de trabajo)
    frames_failed = Signal(str)

    STILL_DELAY_MS = 160

    def __init__(self, controller: Controller, engine: PlaybackEngine, settings: Settings, parent=None):
        super().__init__("Programa", letterbox=True, parent=parent)
        self.c = controller
        self.engine = engine
        self.settings = settings
        self.master_volume = settings.volume()
        self.muted = False

        self.vplayer = QMediaPlayer(self)                    # el audio sale de los clips de audio, no de este
        self.vplayer.setVideoOutput(self.stage.video)
        self._vis_path: Optional[str] = None
        self._vis_kind = ""
        self._vrate = 1.0
        self.proxy_resolver: Callable[[str], str] = lambda path: path      # la ventana lo cambia si usa proxies
        self._mult = 1.0              # velocidad de lanzadera (J/K/L) en valor absoluto
        self._shuttling = False
        self._audio: Dict[int, Tuple[QMediaPlayer, QAudioOutput]] = {}
        self._audio_src: Dict[int, str] = {}

        self.lbl_tc = TimecodeField("00:00:00:00")
        self.lbl_tc.setFixedWidth(112)
        self.lbl_tc.typed.connect(self._on_typed_time)
        self.lbl_tc.scrub_started.connect(self._begin_tc_scrub)
        self.lbl_tc.scrubbed.connect(self._tc_scrub)
        self._scrub_base = 0.0
        self.res_factor = 1.0
        self.lbl_total = QLabel("/ 00:00:00:00")
        self.lbl_total.setObjectName("Hint")
        self.btn_play = _button("▶", "Reproducir / pausar (Espacio)", self.engine.toggle, "PlayButton", "play")
        self.btn_mute = _button("♪", "Silenciar (M)", self.toggle_mute, "MuteButton", "volume")
        self.btn_mute.setFixedWidth(34)
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(int(self.master_volume * 100))
        self.vol.setFixedWidth(90)
        self.vol.valueChanged.connect(self._on_volume)

        row = QHBoxLayout()
        row.setContentsMargins(8, 6, 8, 8)
        self.lbl_rate = QLabel("")
        self.lbl_rate.setObjectName("Hint")
        row.addWidget(self.lbl_tc)
        row.addWidget(self.lbl_rate)
        row.addStretch()
        row.addWidget(_button("⟦", "Marcar entrada de la secuencia (I)", self.c.set_seq_in, "Transport", "mark_in"))
        row.addWidget(_button("⟧", "Marcar salida de la secuencia (O)", self.c.set_seq_out, "Transport", "mark_out"))
        row.addSpacing(8)
        row.addWidget(_button("⇤", "Ir al corte anterior (↑)", self.prev_edit, "Transport", "prev_edit"))
        row.addWidget(_button("◂", "Un fotograma atrás (←)", lambda: self.step_frames(-1), "Transport", "step_back"))
        row.addWidget(self.btn_play)
        row.addWidget(_button("▸", "Un fotograma adelante (→)", lambda: self.step_frames(1), "Transport", "step_fwd"))
        row.addWidget(_button("⇥", "Ir al corte siguiente (↓)", self.next_edit, "Transport", "next_edit"))
        row.addSpacing(8)
        row.addWidget(_button("⤒", "Levantar: borra lo marcado entre I y O y deja el hueco (;)", self._lift, "Transport", "lift"))
        row.addWidget(_button("⤓", "Extraer: borra lo marcado entre I y O y cierra el hueco (')", self._extract, "Transport", "extract"))
        row.addSpacing(8)
        row.addWidget(_button("▣", "Exportar fotograma (Ctrl+Alt+S)", self.take_screenshot, "Transport", "camera"))
        row.addWidget(_button("⛶", "Pantalla completa (F)", self.toggle_fullscreen, "Transport", "fullscreen"))
        row.addStretch()
        row.addWidget(self.lbl_total)
        row.addSpacing(8)
        self.btn_proxy = QToolButton()
        self.btn_proxy.setObjectName("Tool")
        self.btn_proxy.setText("Proxy")
        self.btn_proxy.setCheckable(True)
        self.btn_proxy.setToolTip("Alternar proxies: vista previa ligera de los videos (la exportación usa los originales)")
        self.btn_proxy.clicked.connect(lambda checked=False: self.proxy_toggled.emit(self.btn_proxy.isChecked()))
        row.addWidget(self.btn_proxy)
        row.addWidget(self.btn_mute)
        row.addWidget(self.vol)
        self.root.addLayout(row)

        self.btn_handles = QToolButton()
        self.btn_handles.setObjectName("Tool")
        self.btn_handles.setCheckable(True)
        self.btn_handles.setChecked(True)
        self.btn_handles.setToolTip("Controles directos: mover, escalar, girar y mover el punto de anclaje del clip "
                                    "seleccionado sobre el monitor")
        apply_icon(self.btn_handles, "transform", "▢", 18)
        self.btn_handles.toggled.connect(lambda on: self.transform.set_enabled(on))
        row.insertWidget(row.count() - 3, self.btn_handles)

        self.btn_view = QToolButton()                        # ajustes del monitor: márgenes seguros, bucle, resolución
        self.btn_view.setObjectName("Tool")
        self.btn_view.setText("⚙")
        self.btn_view.setToolTip("Ajustes del monitor: márgenes seguros, reproducir en bucle y resolución de reproducción")
        self.btn_view.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        apply_icon(self.btn_view, "settings", "⚙", 18)
        self.view_menu = QMenu(self.btn_view)
        self.act_safe = self.view_menu.addAction("Márgenes seguros")
        self.act_safe.setCheckable(True)
        self.act_safe.toggled.connect(self.stage.set_safe_margins)
        self.act_loop = self.view_menu.addAction("Reproducir en bucle (lo marcado con I y O)")
        self.act_loop.setCheckable(True)
        self.act_loop.toggled.connect(lambda on: setattr(self.engine, "loop", bool(on)))
        res_menu = self.view_menu.addMenu("Resolución de reproducción")
        self._res_actions = []
        for label, factor in ml.RESOLUTIONS:
            act = res_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(factor == 1.0)
            act.triggered.connect(lambda checked=False, f=factor: self.set_resolution(f))
            self._res_actions.append((act, factor))
        self.btn_view.setMenu(self.view_menu)
        row.insertWidget(row.count() - 3, self.btn_view)

        # ---- servidor de fotogramas (el reproductor nuevo: una sola superficie, fotogramas compuestos por FFmpeg) ----
        self.frame_mode = str(settings.get("playback_engine", "frames")) == "frames"
        self.fs = FrameServer(notify=self.frames_arrived.emit, on_error=self.frames_failed.emit)
        self._rev = 0                              # sube cuando cambia el proyecto (la caché de fotogramas deja de valer)
        self._fs_key: Optional[Tuple[int, float, int]] = None
        self._fs_rev = 0
        self._drag = False                         # arrastrando controles directos: se usa el lienzo rápido de siempre
        self._held = False                         # precarga: el reloj espera a que haya fotogramas listos
        self._preroll_deadline = 0.0
        self._last_restart = 0.0
        self._fs_failures = 0
        self._shown_exact: Optional[int] = None
        self._preroll_timer = QTimer(self)
        self._preroll_timer.setInterval(30)
        self._preroll_timer.timeout.connect(self._preroll_check)
        self.frames_arrived.connect(self._on_frames_arrived)
        self.frames_failed.connect(self._on_frames_failed)
        self.act_frames = self.view_menu.addAction("Servidor de fotogramas (reproductor nuevo)")
        self.act_frames.setCheckable(True)
        self.act_frames.setChecked(self.frame_mode)
        self.act_frames.toggled.connect(self.set_frame_mode)

        self.transform = TransformOverlay(controller, self.stage)
        self.stage.set_top_widget(self.transform)
        self._still_seq = 0
        self.frames = ml.FrameCache()                      # fotogramas exactos ya calculados
        self._still_timer = QTimer(self)
        self._still_timer.setSingleShot(True)
        self._still_timer.setInterval(self.STILL_DELAY_MS)
        self._still_timer.timeout.connect(self._request_still)
        self.still_ready.connect(self._on_still)
        self.preview: Optional[preview_logic.Preview] = None      # vista previa renderizada (efectos y transiciones en movimiento)
        self.use_preview = True
        self._preview_sig: Optional[str] = None
        self._eye = EyedropperOverlay(self.stage)
        self._eye.picked.connect(self._on_eye_click)
        self._eye.cancelled.connect(self.end_eyedropper)
        self._eye_target: Tuple[str, str] = ("", "")
        self._eye_result.connect(self._on_eye_result)

        self.stage.toggle_play.connect(self.engine.toggle)
        controller.subscribe(self._on_event)
        engine.state_changed.connect(self._on_play_state)
        engine.rate_changed.connect(self._on_rate)
        self.sync()

    # ---- eventos ---------------------------------------------------------------------

    def set_preview(self, preview: Optional[preview_logic.Preview]) -> None:
        self.preview = preview
        self._preview_sig = None
        self.refresh_sources()

    def _preview_for(self, t: float) -> Optional[preview_logic.Preview]:
        """La vista previa renderizada, si sigue valiendo (el proyecto no cambió) y cubre el instante t."""
        pv = self.preview
        if pv is None or not self.use_preview or not pv.covers(t):
            return None
        if self._preview_sig is None:
            rng = None if (pv.start <= 1e-6 and abs(pv.end - self.c.project.duration) < 1e-3) else (pv.start, pv.end)
            self._preview_sig = preview_logic.signature(self.c.project, rng)
        return pv if self._preview_sig == pv.sig else None

    def _on_event(self, event: str) -> None:
        if event in ("project", "drag"):
            self._preview_sig = None
            self.frames.clear()                      # el contenido cambió: los fotogramas guardados ya no valen
        if event == "project":
            self._rev += 1
            self._drag = False
            if self.engine.playing and self.frame_mode:
                self.fs.stop_stream()                # lo editado mientras suena se oye/ve desde el siguiente tramo
                self._last_restart = 0.0
        elif event == "drag":
            self._drag = True
        if event in ("playhead", "project", "drag"):
            self.sync()
        if event in ("project", "title"):
            self._update_total()

    def _on_play_state(self, playing: bool) -> None:
        apply_icon(self.btn_play, "pause" if playing else "play", "❚❚" if playing else "▶", 22)
        if self.frame_mode:
            if playing and self.engine.rate > 0:
                if not self.fs.stream_alive():
                    self._begin_stream()
            else:
                self.fs.stop_stream()
                self._release_clock()
        self.sync()

    # ---- servidor de fotogramas ----------------------------------------------------------------------

    def _frame_no(self, t: float) -> int:
        return int(round(t * max(1.0, self.c.project.fps)))

    def _ensure_configured(self) -> None:
        proj = self.c.project
        width = max(160, (self._still_width() + 79) // 80 * 80)
        scale = round(preview_scale(proj.width, width), 4)
        key = (self._rev, scale, id(self.proxy_resolver))
        if key == self._fs_key:
            return
        self._fs_key = key
        self._fs_rev += 1
        clone = proj.clone()
        for c in clone.clips:
            if c.kind == "video":
                c.path = self.proxy_resolver(c.path)          # con proxies activados se compone con los ligeros
        self.fs.configure(clone, scale, self._fs_rev)

    def scope_frame(self):
        """(clave, Frame) del fotograma bajo el cabezal para los ámbitos de video; si aún no está lo pide al servidor
        (con el del fotograma más cercano mientras tanto). None si no hay nada que mostrar."""
        n = self._frame_no(self.c.playhead)
        self._ensure_configured()
        f = self.fs.get(n)
        if f is None:
            self.fs.request(n)
            near = self.fs.nearest(n, 3)
            return None if near is None else ((self._fs_rev, near[0]), near[1])
        return (self._fs_rev, n), f

    def _begin_stream(self) -> None:
        self._ensure_configured()
        n = self._frame_no(self.c.playhead)
        self.fs.start_stream(n)
        self._last_restart = time.monotonic()
        if self.engine.playing:
            self.engine.clock.hold()                           # precarga como FilmCraft: el reloj espera a los primeros fotogramas
            self._held = True
            self._preroll_deadline = time.monotonic() + PREROLL_TIMEOUT_S
            self._preroll_timer.start()

    def _release_clock(self) -> None:
        self._preroll_timer.stop()
        if self._held:
            self._held = False
            self.engine.clock.release()

    def _preroll_check(self) -> None:
        n = self._frame_no(self.c.playhead)
        ready = self.fs.ready_ahead(n, PREROLL_FRAMES) >= PREROLL_FRAMES
        if ready or time.monotonic() > self._preroll_deadline or not self.fs.stream_alive():
            self._release_clock()
            self.sync()

    def _on_frames_arrived(self) -> None:
        if not self.frame_mode or self._drag:
            return
        n = self._frame_no(self.c.playhead)
        if self._shown_exact != n and self.fs.get(n) is not None:
            self._display(n)

    def _on_frames_failed(self, message: str) -> None:
        logging.error("Servidor de fotogramas: %s", message)
        self._fs_failures += 1
        if "Faltan archivos" in message:
            self.status.emit("Faltan archivos de medios: esos clips se ven en negro.")
            return
        if self._fs_failures >= 2 and self.frame_mode:
            self.status.emit("El servidor de fotogramas falló: volví al reproductor clásico (ver el registro).")
            self.act_frames.setChecked(False)

    def set_frame_mode(self, on: bool) -> None:
        self.frame_mode = bool(on)
        self.settings.set("playback_engine", "frames" if on else "classic")
        self.fs.stop_stream()
        self._release_clock()
        if not on:
            self.stage.hide_frame()
            self.refresh_sources()
        else:
            self._fs_failures = 0
            self._fs_key = None
            self.sync()

    def _display(self, n: int) -> bool:
        """Enseña el fotograma n si ya está calculado; si no, el más cercano que se tenga (nunca un destello en negro)."""
        f = self.fs.get(n)
        exact = f is not None
        if f is None:
            near = self.fs.nearest(n, max(2, int(self.c.project.fps)))
            f = near[1] if near is not None else None
        if f is None:
            if not self.stage.frame_visible():
                self.stage.show_black()
            return False
        self.stage.show_frame(f.data, f.w, f.h)
        self._shown_exact = n if exact else None
        return exact

    def _park_classic(self) -> None:
        """Con el servidor de fotogramas activo, el reproductor clásico de video queda quieto."""
        if self._vis_path is not None:
            self.vplayer.pause()
            self.vplayer.setSource(QUrl())
            self._vis_path, self._vis_kind = None, ""
        self._still_seq += 1
        self._still_timer.stop()
        self.stage.hide_still()
        self.stage.set_canvas(None)
        self.stage.set_texts([], self.c.project.width, self.c.project.height)

    def _sync_frames(self, t: float, playing: bool) -> bool:
        proj = self.c.project
        if proj.duration <= 1e-6:
            return False
        self._park_classic()
        self._ensure_configured()
        n = self._frame_no(t)
        self.fs.set_playhead(n)
        self._display(n)
        if playing:
            now = time.monotonic()
            if not self._held and now - self._last_restart > 2.0:
                fps = max(1.0, proj.fps)
                behind = n > self.fs.stream_end() + int(fps)           # FFmpeg no da abasto: salta al cabezal
                before = n < self.fs.stream_start() - 1 and not self.fs.get(n)   # el usuario saltó hacia atrás
                if behind or before or not self.fs.stream_alive():
                    if n < int(proj.duration * fps) - 1:
                        self.fs.start_stream(n)
                        self._last_restart = now
        else:
            self.fs.request(n)
        return True

    def _on_rate(self, rate: float) -> None:
        self.lbl_rate.setText("" if abs(rate) == 1.0 else ("« " if rate < 0 else "» ") + f"{abs(rate):g}×")

    def _update_total(self) -> None:
        p = self.c.project
        self.lbl_total.setText("/ " + fmt_tc(p.duration, p.fps))

    # ---- sincronización con el instante actual -----------------------------------------------

    def sync(self) -> None:
        proj = self.c.project
        t = self.c.playhead
        st = frame_at(proj, t)
        shuttle = self.engine.rate if self.engine.playing else 1.0
        playing = self.engine.playing and shuttle > 0           # hacia atrás los reproductores solo "saltan" (no hay audio)
        self._mult = abs(shuttle)
        self._shuttling = self.engine.playing and abs(shuttle) != 1.0
        self.stage.set_project_size(proj.width, proj.height)
        self.lbl_tc.set_time_text(fmt_tc(t, proj.fps))
        if self.frame_mode and not self._drag and self._sync_frames(t, playing):
            self._sync_audio(st, playing and not self._held)
            return
        self.stage.hide_frame()
        pv = self._preview_for(t)
        if pv is not None:
            self._sync_preview(pv, t, playing)
            self._sync_audio(st, playing)
            return
        self._sync_visual(st, playing)
        self.stage.set_texts(st.texts, proj.width, proj.height)
        self._sync_audio(st, playing)
        self._sync_motion(st, playing)

    def _sync_preview(self, pv, t: float, playing: bool) -> None:
        """Reproduce la vista previa renderizada en lugar de componer en vivo (se ven efectos y transiciones)."""
        self._still_seq += 1
        self._still_timer.stop()
        self.stage.hide_still()
        self.stage.set_canvas(None)
        self.stage.set_texts([], self.c.project.width, self.c.project.height)
        self.stage.show_video()
        target = to_ms(t - pv.start)
        if self._vis_path != pv.path or self._vis_kind != "video":
            self._vis_path, self._vis_kind = pv.path, "video"
            self.vplayer.setSource(QUrl.fromLocalFile(pv.path))
            self.vplayer.setPosition(target)
        elif needs_seek(self.vplayer.position(), target, playing):
            self.vplayer.setPosition(target)
        rate = max(0.1, self._mult)
        if abs(rate - self._vrate) > 1e-6:
            self._vrate = rate
            self.vplayer.setPlaybackRate(rate)
        state = self.vplayer.playbackState()
        if playing and state != QMediaPlayer.PlaybackState.PlayingState:
            self.vplayer.play()
        elif not playing and state != QMediaPlayer.PlaybackState.PausedState:
            self.vplayer.pause()

    # ---- Controles del clip: vista en vivo (posición/escala) y fotograma exacto en pausa ------------------

    def _sync_motion(self, st, playing: bool) -> None:
        vis = st.visual
        self._still_seq += 1                                   # cualquier cambio invalida un fotograma exacto en camino
        self.stage.hide_still()
        if vis is None or vis.kind not in ("video", "image"):
            self.stage.set_canvas(None)
            self._still_timer.stop()
            return
        t = self.c.playhead
        tl = t - vis.start
        if not playing and motion_preview.any_motion_at(self.c.project, t):
            cached = self.frames.get(self._frame_no(t), self._still_width())
            if cached is not None and self.stage.show_still(cached):        # ya estaba calculado: sin esperas
                self._still_timer.stop()
                return
        if motion_preview.clip_has_motion(vis, tl):
            self.stage.set_canvas(*self._canvas_args(vis, tl))
        else:
            self.stage.set_canvas(None)
        if playing or not motion_preview.any_motion_at(self.c.project, t):
            self._still_timer.stop()
            return
        self._still_timer.start()

    def _canvas_args(self, vis, tl: float):
        """(parámetros de pintura, opacidad, imagen fija) del clip con movimiento para el lienzo."""
        proj = self.c.project
        fr = self.stage.frame_rect()
        g = th.Geometry(fr.x(), fr.y(), max(fr.width(), 1), max(fr.height(), 1), proj.width, proj.height)
        try:
            info = self.c.info(vis.path)
            lw, lh = th.fit_size(info.width, info.height, proj.width, proj.height)
        except Exception:                                      # noqa: BLE001
            lw, lh = float(proj.width), float(proj.height)
        params = th.paint_params(motion.transform_at(vis, tl), g, lw, lh)
        static = QImage(self.proxy_resolver(vis.path)) if vis.kind == "image" else None
        return params, motion.value_at(vis, "opacity", tl), static

    # ---- gotero del croma ----------------------------------------------------------------------

    def begin_eyedropper(self, clip_id: str, fx_id: str = "") -> None:
        """Activa el gotero: el próximo clic sobre el monitor toma el color de ESE clip (sin efectos ni otras pistas)."""
        self._eye_target = (clip_id, fx_id)
        self._eye.start(self.stage.rect())

    def end_eyedropper(self) -> None:
        self._eye.stop()
        self.eyedropper_finished.emit()

    def _on_eye_click(self, px: float, py: float) -> None:
        r = self.stage.frame_rect()
        frac = fx_logic.frame_fraction(px, py, (r.x(), r.y(), r.width(), r.height()))
        clip_id, fx_id = self._eye_target
        if frac is None:
            self.status.emit("Haz clic dentro de la imagen del video.")
            return
        self.end_eyedropper()
        proj, t = self.c.project.clone(), self.c.playhead
        self.status.emit("Tomando color…")

        def work() -> None:
            from pyedit import preview
            png = motion_preview.raw_clip_still(proj, clip_id, t, 960)
            self._eye_result.emit(clip_id, fx_id, preview.sample_png(png, *frac) if png else None)
        threading.Thread(target=work, daemon=True).start()

    def _on_eye_result(self, clip_id: str, fx_id: str, color) -> None:
        if not color:
            self.status.emit("No se pudo tomar el color.")
            return
        self.color_picked.emit(clip_id, fx_id, color)

    def _lift(self) -> None:
        if not self.c.lift_range():
            self.status.emit("Marca una entrada y una salida primero (I y O).")

    def _extract(self) -> None:
        if not self.c.extract_range():
            self.status.emit("Marca una entrada y una salida primero (I y O).")

    def set_resolution(self, factor: float) -> None:
        """Resolución de reproducción (como Premiere): menos píxeles en el fotograma exacto que se renderiza en pausa."""
        self.res_factor = float(factor)
        for act, f in self._res_actions:
            act.setChecked(abs(f - factor) < 1e-9)
        self.sync()

    def _on_typed_time(self, text: str) -> None:
        proj = self.c.project
        try:
            frames = ml.parse_typed_time(text, proj.fps, round(self.c.playhead * proj.fps))
        except ValueError as exc:
            self.status.emit(str(exc))
            self.lbl_tc.set_time_text(fmt_tc(self.c.playhead, proj.fps))
            return
        self.engine.pause()
        self.c.set_playhead(max(0.0, frames / max(1.0, proj.fps)))
        self.lbl_tc.set_time_text(fmt_tc(self.c.playhead, proj.fps))

    def _begin_tc_scrub(self) -> None:
        self.engine.pause()
        self._scrub_base = self.c.playhead

    def _tc_scrub(self, frames: int) -> None:
        self.c.set_playhead(max(0.0, self._scrub_base + frames / max(1.0, self.c.project.fps)))

    def _frame_no(self, t: float) -> int:
        return int(round(t * max(1.0, self.c.project.fps)))

    def _still_width(self) -> int:
        return ml.still_width(self.stage.width(), self.res_factor)

    def _request_still(self) -> None:
        proj, t, seq = self.c.project.clone(), self.c.playhead, self._still_seq
        width = self._still_width()
        frame = self._frame_no(t)

        def work() -> None:
            png = motion_preview.render_still(proj, t, width)
            self.still_ready.emit(seq, (frame, width, png))
        threading.Thread(target=work, daemon=True).start()

    def _on_still(self, seq: int, result) -> None:
        frame, width, png = result if isinstance(result, tuple) else (0, 0, result)
        if png and seq == self._still_seq:
            self.frames.put(frame, width, png)               # se guarda aunque llegue tarde, si el proyecto no cambió
        if seq != self._still_seq or not png or self.engine.playing:
            return
        self.stage.show_still(png)

    def _sync_visual(self, st, playing: bool) -> None:
        vis = st.visual
        if vis is None:
            if self._vis_path is not None:
                self.vplayer.pause()
                self.vplayer.setSource(QUrl())
                self._vis_path, self._vis_kind = None, ""
            self.stage.show_black()
            return
        if vis.kind == "image":
            if self._vis_kind != "image":
                self.vplayer.pause()
                self.vplayer.setSource(QUrl())
            self._vis_path, self._vis_kind = vis.path, "image"
            self.stage.show_image(vis.path)
            return

        self.stage.show_video()
        target = to_ms(st.visual_position)
        if self._vis_path != vis.path or self._vis_kind != "video":
            self._vis_path, self._vis_kind = vis.path, "video"
            self.vplayer.setSource(QUrl.fromLocalFile(self.proxy_resolver(vis.path)))
            self.vplayer.setPosition(target)
        elif needs_seek(self.vplayer.position(), target, playing):
            self.vplayer.setPosition(target)
        rate = max(0.1, float(vis.speed) * self._mult)
        if abs(rate - self._vrate) > 1e-6:
            self._vrate = rate
            self.vplayer.setPlaybackRate(rate)
        state = self.vplayer.playbackState()
        if playing and state != QMediaPlayer.PlaybackState.PlayingState:
            self.vplayer.play()
        elif not playing and state != QMediaPlayer.PlaybackState.PausedState:
            self.vplayer.pause()

    def refresh_sources(self) -> None:
        """Vuelve a abrir el video visible (al activar o desactivar los proxies, o cuando uno queda listo)."""
        self.vplayer.pause()
        self.vplayer.setSource(QUrl())
        self._vis_path, self._vis_kind = None, ""
        self._rev += 1                                          # proxies activados/listos: se vuelve a componer
        self.sync()

    def _audio_player(self, track: int) -> Tuple[QMediaPlayer, QAudioOutput]:
        if track not in self._audio:
            player = QMediaPlayer(self)
            out = QAudioOutput(self)
            player.setAudioOutput(out)
            self._audio[track] = (player, out)
        return self._audio[track]

    def _sync_audio(self, st, playing: bool) -> None:
        by_track = {}
        for cue in st.audio:
            clip = self.c.project.clip(cue.clip_id)
            if clip is not None:
                by_track[clip.track] = cue
        for track, cue in by_track.items():
            player, out = self._audio_player(track)
            target = to_ms(cue.position)
            if self._audio_src.get(track) != cue.path:
                self._audio_src[track] = cue.path
                player.setSource(QUrl.fromLocalFile(cue.path))
                player.setPosition(target)
            elif needs_seek(player.position(), target, playing):
                player.setPosition(target)
            out.setVolume(0.0 if (self.muted or self._shuttling) else min(1.0, cue.gain * self.master_volume))
            player.setPlaybackRate(max(0.1, float(cue.speed) * self._mult))
            state = player.playbackState()
            if playing and state != QMediaPlayer.PlaybackState.PlayingState:
                player.play()
            elif not playing and state == QMediaPlayer.PlaybackState.PlayingState:
                player.pause()
        for track, (player, _) in self._audio.items():
            if track not in by_track and player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                player.pause()

    # ---- volumen ---------------------------------------------------------------------------------

    def set_master_volume(self, volume: float) -> None:
        self.master_volume = max(0.0, min(1.0, volume))
        self.vol.setValue(int(self.master_volume * 100))

    def _on_volume(self, value: int) -> None:
        self.master_volume = value / 100.0
        if value > 0 and self.muted:
            self.muted = False
            apply_icon(self.btn_mute, "volume", "♪")
        self.sync()

    def toggle_mute(self) -> None:
        self.muted = not self.muted
        apply_icon(self.btn_mute, "mute" if self.muted else "volume", "✕" if self.muted else "♪")
        self.sync()

    # ---- navegación ---------------------------------------------------------------------------------

    def step_frames(self, frames: int) -> None:
        self.engine.pause()
        self.c.set_playhead(self.c.playhead + frames / max(1.0, self.c.project.fps))

    def prev_edit(self) -> None:
        self.engine.pause()
        self.c.set_playhead(previous_edit(edit_points(self.c.project), self.c.playhead))

    def next_edit(self) -> None:
        self.engine.pause()
        t = next_edit(edit_points(self.c.project), self.c.playhead)
        if t is not None:
            self.c.set_playhead(t)

    def take_screenshot(self) -> None:
        img = capture_stage(self.stage)
        if img is None:
            self.status.emit("No hay imagen para capturar.")
            return
        try:
            path = save_capture(img, self.settings.capture_dir())
        except OSError as exc:
            self.status.emit(str(exc))
            return
        logging.info("Captura guardada en %s", path)
        self.status.emit(f"Captura guardada: {path}")

    def shutdown(self) -> None:
        self.exit_fullscreen()
        self.fs.shutdown()
        self.vplayer.stop()
        for player, _ in self._audio.values():
            player.stop()


# --------------------------------------------------------------------------
# Monitor de origen = tu reproductor
# --------------------------------------------------------------------------

class MarkSlider(QSlider):
    """Barra de tiempo que dibuja el rango de entrada/salida marcado."""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.in_frac: Optional[float] = None
        self.out_frac: Optional[float] = None

    def set_marks(self, in_frac: Optional[float], out_frac: Optional[float]) -> None:
        self.in_frac, self.out_frac = in_frac, out_frac
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.in_frac is None and self.out_frac is None:
            return
        p = QPainter(self)
        left, span = 6, max(1, self.width() - 12)
        a = left + span * (self.in_frac if self.in_frac is not None else 0.0)
        b = left + span * (self.out_frac if self.out_frac is not None else 1.0)
        p.fillRect(int(a), self.height() - 5, max(1, int(b - a)), 4, QColor(250, 204, 21, 200))
        p.setPen(QPen(QColor("#facc15"), 2))
        if self.in_frac is not None:
            p.drawLine(int(a), 1, int(a), self.height() - 1)
        if self.out_frac is not None:
            p.drawLine(int(b), 1, int(b), self.height() - 1)
        p.end()


class SourceMonitor(MonitorBase):
    """Visor de archivos sueltos + marcas I/O + Insertar / Sobrescribir."""

    insert_requested = Signal(str, float, object, bool)       # ruta, entrada (s), salida (s | None), ripple
    status = Signal(str)
    loaded = Signal(str)

    def __init__(self, settings: Settings, lists: UserLists, parent=None, cache: Optional[MediaCache] = None,
                 theme: str = ""):
        super().__init__("Origen", letterbox=False, parent=parent)
        self.settings = settings
        self.lists = lists
        self.path: Optional[str] = None
        self.marks = SourceMarks()
        self.subtitles: List[Tuple[float, float, str]] = []
        self.queue: List[str] = []
        self.index = -1
        self.mode = "Normal"
        self.is_dragging = False
        self.is_muted = False
        self._previous_volume = settings.volume()
        self._pending: Optional[Tuple[str, int]] = None        # ("seek", ms) | ("resume", 0)
        self._streams: Tuple[bool, bool] = (True, True)         # (tiene video, tiene audio) del medio abierto

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.audio.setVolume(settings.volume())
        self.player.setVideoOutput(self.stage.video)
        self.stage.show_splash("<b>Origen</b><br><br>"
                               "Doble clic en un clip del panel <i>Proyecto</i> para verlo aquí")

        # --- barra de tiempo
        self.lbl_cur = QLabel("00:00")
        self.lbl_cur.setObjectName("Timecode")
        self.lbl_total = QLabel("00:00")
        # Con la caché de medios: línea de tiempo con miniaturas, onda, zoom y rango I/O arrastrable (MediaStrip).
        # Sin caché (pruebas, usos sueltos) queda la barra sencilla de siempre.
        self.strip: Optional[MediaStrip] = None
        self.slider = MarkSlider()
        self.slider.setRange(0, 1000)
        self.slider.sliderPressed.connect(self._slider_pressed)
        self.slider.sliderReleased.connect(self._slider_released)
        self.slider.sliderMoved.connect(self._slider_moved)
        timeline = QHBoxLayout()
        timeline.setContentsMargins(8, 6, 8, 0)
        timeline.addWidget(self.lbl_cur)
        if cache is not None:
            self.strip = MediaStrip(cache, theme or str(settings.get("theme")))
            self.strip.seek_requested.connect(self._strip_seek)
            self.strip.scrub_started.connect(self._slider_pressed)
            self.strip.scrub_ended.connect(self._strip_released)
            self.strip.marks_changed.connect(self._strip_marks)
            self.slider.hide()
            timeline.addWidget(self.strip, 1)
        else:
            timeline.addWidget(self.slider, 1)
        timeline.addWidget(self.lbl_total)
        self.root.addLayout(timeline)

        # --- transporte
        self.btn_mode = _button("Normal", "Modo de reproducción (Normal / Repetir / Aleatorio)", self.cycle_mode)
        self.btn_play = _button("▶", "Reproducir / pausar (Espacio)", self.toggle_play, "PlayButton", "play")
        self.btn_mute = _button("♪", "Silenciar (M)", self.toggle_mute, "MuteButton", "volume")
        self.btn_mute.setFixedWidth(34)
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(int(settings.volume() * 100))
        self.vol.setFixedWidth(80)
        self.vol.valueChanged.connect(self._on_volume)
        self.speed = QComboBox()
        for label, rate in (("0.5x", 0.5), ("0.75x", 0.75), ("1x", 1.0), ("1.25x", 1.25), ("1.5x", 1.5), ("2x", 2.0)):
            self.speed.addItem(label, rate)
        self.speed.setCurrentIndex(2)
        self.speed.currentIndexChanged.connect(self._on_speed)

        self.btn_mode.setParent(self)                      # el modo y la velocidad viven en el menú «⋯»
        self.btn_mode.hide()
        self.speed.setParent(self)
        self.speed.hide()
        self.btn_more = QToolButton()
        self.btn_more.setObjectName("Tool")
        apply_icon(self.btn_more, "more", "⋯")
        self.btn_more.setToolTip("Más opciones del monitor de origen")
        self.btn_more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu_more = QMenu(self.btn_more)
        self.menu_more.aboutToShow.connect(self._fill_more_menu)
        self.btn_more.setMenu(self.menu_more)

        row1 = QHBoxLayout()
        row1.setContentsMargins(8, 4, 8, 0)
        row1.addWidget(_button("⟦", "Marcar entrada (I)", self.mark_in, "Transport", "mark_in"))
        row1.addWidget(_button("⟧", "Marcar salida (O)", self.mark_out, "Transport", "mark_out"))
        row1.addWidget(_button("✕", "Borrar marcas de entrada y salida", self.clear_marks, "Transport", "clear_marks"))
        row1.addStretch()
        row1.addWidget(_button("◂", "Atrás 5 segundos (←)", lambda: self.seek_relative(-5000), "Transport", "step_back"))
        row1.addWidget(self.btn_play)
        row1.addWidget(_button("▸", "Adelante 5 segundos (→)", lambda: self.seek_relative(5000), "Transport", "step_fwd"))
        row1.addStretch()
        row1.addWidget(self.btn_mute)
        row1.addWidget(self.vol)
        row1.addWidget(self.btn_more)
        self.root.addLayout(row1)

        self.lbl_marks = QLabel("")
        self.lbl_marks.setObjectName("Hint")
        row2 = QHBoxLayout()
        row2.setContentsMargins(8, 4, 8, 8)
        row2.addWidget(self.lbl_marks, 1)
        # arrastrar a la línea de tiempo: solo el video, solo el audio (o ambos: mantén el clic sobre la pantalla)
        self.drag_video = DragHandle("video", self.drag_payload, self._drag_colors)
        apply_icon(self.drag_video, "film", "V", 18)
        self.drag_video.setToolTip("Arrastra a la línea de tiempo SOLO el video (con las marcas de entrada/salida)")
        self.drag_audio = DragHandle("audio", self.drag_payload, self._drag_colors)
        apply_icon(self.drag_audio, "music", "A", 18)
        self.drag_audio.setToolTip("Arrastra a la línea de tiempo SOLO el audio (con las marcas de entrada/salida)")
        row2.addWidget(self.drag_video)
        row2.addWidget(self.drag_audio)
        row2.addWidget(_button("Insertar", "Insertar en el cabezal empujando lo que sigue (,)",
                               lambda: self._request_insert(True)))
        row2.addWidget(_button("Sobrescribir", "Sobrescribir en el cabezal (.)",
                               lambda: self._request_insert(False)))
        row2.addWidget(_button("▣", "Exportar fotograma", self.take_screenshot, "Transport", "camera"))
        row2.addWidget(_button("⛶", "Pantalla completa (F)", self.toggle_fullscreen, "Transport", "fullscreen"))
        self.root.addLayout(row2)

        self.stage.toggle_play.connect(self.toggle_play)
        self.stage.grab_requested.connect(self._grab_drag)
        self._update_drag_state()
        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.mediaStatusChanged.connect(self._on_media_status)
        self.player.errorOccurred.connect(self._on_error)

    # ---- cola (la lista Medios) ------------------------------------------------------------

    def set_queue(self, paths: List[str]) -> None:
        self.queue = list(paths)
        self.index = self.queue.index(self.path) if self.path in self.queue else -1

    # ---- cargar un archivo --------------------------------------------------------------------

    def load(self, path: str, seek_ms: Optional[int] = None) -> None:
        path = os.path.abspath(path)
        self.player.stop()
        self.player.setSource(QUrl())
        self.marks.clear()
        self._refresh_marks()
        self.subtitles = []
        self.stage.set_caption("")
        self.path = path
        self.index = self.queue.index(path) if path in self.queue else -1
        self.title_label.setText(f"Origen: {os.path.basename(path)}")
        self.slider.setValue(0)
        self._streams = self._media_streams(path)
        self._update_drag_state()
        if self.strip is not None:
            self.strip.set_media(path, 0.0, *self._streams)
        self.lbl_cur.setText("00:00")
        self.lbl_total.setText("00:00")

        srt = os.path.splitext(path)[0] + ".srt"
        if os.path.exists(srt):
            try:
                self.subtitles = load_srt(srt)
                self.status.emit(f"Subtítulo cargado: {os.path.basename(srt)}")
            except OSError as exc:
                logging.error("No pude leer %s: %s", srt, exc)

        if is_image(path):
            self.stage.show_image(path)
            self.status.emit(f"Imagen activa: {os.path.basename(path)}")
        else:
            if is_audio_file(path):
                self.stage.show_splash(f"♪<br>{os.path.basename(path)}")
            else:
                self.stage.show_video()
            self._pending = ("seek", seek_ms) if seek_ms is not None else ("resume", 0)
            self.player.setSource(QUrl.fromLocalFile(path))
            if self.settings.get("auto_play", True):
                self.player.play()
            self.status.emit(f"Medio activo: {os.path.basename(path)}")
        logging.info("Medio cargado en el monitor de origen: %s", path)
        self.loaded.emit(path)

    # ---- transporte -----------------------------------------------------------------------------

    def toggle_play(self) -> None:
        if not self.path or is_image(self.path):
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def pause(self) -> None:
        self.player.pause()

    def is_playing(self) -> bool:
        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def seek_relative(self, ms: int) -> None:
        dur = self.player.duration()
        new = max(0, self.player.position() + ms)
        self.player.setPosition(min(new, dur) if dur > 0 else new)

    def _fill_more_menu(self) -> None:
        """Menú «⋯»: lo que Premiere esconde fuera del transporte principal."""
        m = self.menu_more
        m.clear()
        m.addAction("Anterior de la lista", self.play_previous)
        m.addAction("Siguiente de la lista", self.play_next)
        m.addSeparator()
        m.addAction(f"Modo de reproducción: {self.mode} (cambiar)", self.cycle_mode)
        speeds = m.addMenu("Velocidad")
        for i in range(self.speed.count()):
            act = speeds.addAction(self.speed.itemText(i), lambda idx=i: self.speed.setCurrentIndex(idx))
            act.setCheckable(True)
            act.setChecked(i == self.speed.currentIndex())

    def cycle_mode(self) -> None:
        self.mode = cycle_mode(self.mode)
        self.btn_mode.setText({"Normal": "Normal", "Repetir": "Repetir", "Aleatorio": "Aleatorio"}[self.mode])
        logging.info("Modo de reproducción: %s", self.mode)

    def play_next(self) -> None:
        idx = next_index(self.index, len(self.queue), self.mode)
        if idx >= 0:
            self.load(self.queue[idx])

    def play_previous(self) -> None:
        idx = previous_index(self.index, len(self.queue))
        if idx >= 0:
            self.load(self.queue[idx])

    def current_position_ms(self) -> int:
        return int(self.player.position())

    # ---- volumen / velocidad ------------------------------------------------------------------------

    def set_volume(self, volume: float) -> None:
        self.vol.setValue(int(max(0.0, min(1.0, volume)) * 100))

    def _on_volume(self, value: int) -> None:
        vol = value / 100.0
        self.audio.setVolume(vol)
        if vol > 0 and self.is_muted:
            self.is_muted = False
            apply_icon(self.btn_mute, "volume", "♪")
        elif vol == 0 and not self.is_muted:
            self.is_muted = True
            apply_icon(self.btn_mute, "mute", "✕")

    def toggle_mute(self) -> None:
        if not self.is_muted:
            self._previous_volume = self.audio.volume()
            self.vol.setValue(0)
            self.is_muted = True
            apply_icon(self.btn_mute, "mute", "✕")
        else:
            self.vol.setValue(int(self._previous_volume * 100) if self._previous_volume > 0 else 80)
            self.is_muted = False
            apply_icon(self.btn_mute, "volume", "♪")

    def _on_speed(self, _index: int) -> None:
        rate = float(self.speed.currentData() or 1.0)
        self.player.setPlaybackRate(rate)
        self.status.emit(f"Velocidad: {rate:g}x")

    # ---- barra de tiempo ------------------------------------------------------------------------------

    def _slider_pressed(self) -> None:
        self.is_dragging = True

    def _slider_released(self) -> None:
        self.is_dragging = False
        dur = self.player.duration()
        self.player.setPosition(int(self.slider.value() / 1000.0 * dur))

    def _slider_moved(self, value: int) -> None:
        self.lbl_cur.setText(fmt_time_ms(int(value / 1000.0 * self.player.duration())))

    def _on_position(self, pos: int) -> None:
        if self.is_dragging:
            return
        dur = self.player.duration()
        if dur > 0:
            self.slider.setValue(int(pos / dur * 1000))
        if self.strip is not None:
            self.strip.set_position(pos / 1000.0)
        self.lbl_cur.setText(fmt_time_ms(pos))
        if self.path:
            self.lists.remember_position(self.path, pos)
        if self.subtitles:
            sec = pos / 1000.0
            self.stage.set_caption(next((t for s, e, t in self.subtitles if s <= sec <= e), ""))

    # ---- tira de miniaturas (MediaStrip) ------------------------------------------------------------------------

    @staticmethod
    def _media_streams(path: str) -> Tuple[bool, bool]:
        """(tiene video, tiene audio) del archivo; si no se puede sondear, se deduce de la extensión."""
        if is_image(path):
            return True, False
        try:
            info = probe(path)
            return bool(info.has_video), bool(info.has_audio)
        except Exception:                                      # noqa: BLE001 - un archivo raro no debe romper el monitor
            return (not is_audio_file(path)), True

    # ---- arrastrar video / audio / ambos a la línea de tiempo ---------------------------------------------------

    def drag_payload(self, mode: str) -> Optional[DragPayload]:
        """Lo que se arrastra: el medio abierto, con el rango de las marcas I/O y el modo pedido."""
        if not self.path:
            return None
        src_in, src_out = self.marks.span_seconds()
        return DragPayload(self.path, mode, src_in, src_out)

    def _drag_colors(self) -> Tuple[str, str]:
        from .theme import timeline_palette
        pal = timeline_palette(str(self.settings.get("theme")))
        return pal["accent"], pal["on_accent"]

    def _update_drag_state(self) -> None:
        modes = available_modes(self._streams[0], self._streams[1], bool(self.path and is_image(self.path)))
        has = bool(self.path)
        self.drag_video.setEnabled(has and modes["video"])
        self.drag_audio.setEnabled(has and modes["audio"])
        self.stage.grab_enabled = has and (modes["video"] or modes["audio"])

    def _grab_drag(self) -> None:
        """Agarre: mantener el clic sobre la pantalla y arrastrar = video + audio juntos (sincronizados)."""
        payload = self.drag_payload("both")
        if payload is not None:
            fill, text = self._drag_colors()
            start_drag(self.stage, payload, fill, text)

    def _strip_seek(self, seconds: float) -> None:
        self.player.setPosition(int(seconds * 1000))
        self.lbl_cur.setText(fmt_time_ms(int(seconds * 1000)))

    def _strip_released(self) -> None:
        self.is_dragging = False

    def _strip_marks(self, a, b) -> None:
        self.marks.in_ms = None if a is None else int(a * 1000)
        self.marks.out_ms = None if b is None else int(b * 1000)
        self._refresh_marks(from_strip=True)

    def _on_duration(self, dur: int) -> None:
        self.lbl_total.setText(fmt_time_ms(dur))
        if self.strip is not None and dur > 0:
            self.strip.set_duration(dur / 1000.0)
        if dur > 0 and self._pending and self.path:
            kind, ms = self._pending
            self._pending = None
            if kind == "resume":
                ms = self.lists.resume_position(self.path, dur)
                if ms:
                    self.status.emit(f"Reanudando desde: {fmt_time_ms(ms)}")
            if ms:
                self.player.setPosition(ms)
        self._refresh_marks()

    def _on_state(self, state) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        apply_icon(self.btn_play, "pause" if playing else "play", "❚❚" if playing else "▶", 22)

    def _on_media_status(self, status) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            if self.mode == "Repetir":
                self.player.setPosition(0)
                self.player.play()
            else:
                self.play_next()

    def _on_error(self, error, message: str) -> None:
        logging.error("Error multimedia: %s", message)
        self.status.emit(f"Error de reproducción: {message or 'archivo dañado o formato no compatible'}")

    # ---- marcas I/O -------------------------------------------------------------------------------------

    def mark_in(self) -> None:
        if not self.path:
            return
        self.marks.set_in(self.player.position(), self.player.duration())
        self._refresh_marks()

    def mark_out(self) -> None:
        if not self.path:
            return
        self.marks.set_out(self.player.position(), self.player.duration())
        self._refresh_marks()

    def clear_marks(self) -> None:
        self.marks.clear()
        self._refresh_marks()

    def mark_whole_clip(self) -> None:
        """X: entrada al principio y salida al final del archivo."""
        dur = self.player.duration()
        if not self.path or dur <= 0:
            return
        self.marks.in_ms, self.marks.out_ms = 0, int(dur)
        self._refresh_marks()

    def go_to_in(self) -> None:
        if self.marks.in_ms is not None:
            self.player.setPosition(self.marks.in_ms)

    def go_to_out(self) -> None:
        if self.marks.out_ms is not None:
            self.player.setPosition(self.marks.out_ms)

    def clear_in(self) -> None:
        self.marks.in_ms = None
        self._refresh_marks()

    def clear_out(self) -> None:
        self.marks.out_ms = None
        self._refresh_marks()

    def _refresh_marks(self, from_strip: bool = False) -> None:
        dur = max(1, self.player.duration())
        m = self.marks
        self.slider.set_marks(None if m.in_ms is None else m.in_ms / dur,
                              None if m.out_ms is None else m.out_ms / dur)
        if self.strip is not None and not from_strip:
            self.strip.set_marks(None if m.in_ms is None else m.in_ms / 1000.0,
                                 None if m.out_ms is None else m.out_ms / 1000.0)
        if m.in_ms is None and m.out_ms is None:
            self.lbl_marks.setText("")
            return
        a = m.in_ms or 0
        b = m.out_ms if m.out_ms is not None else self.player.duration()
        self.lbl_marks.setText(f"  Entrada {fmt_time_ms(a)} · Salida {fmt_time_ms(b)} · {fmt_time_ms(max(0, b - a))}")

    def _request_insert(self, ripple: bool) -> None:
        if not self.path:
            self.status.emit("Abre un archivo en el monitor de origen primero.")
            return
        src_in, src_out = self.marks.span_seconds()
        self.insert_requested.emit(self.path, src_in, src_out, ripple)

    def request_insert(self, ripple: bool) -> None:
        self._request_insert(ripple)

    # ---- captura ---------------------------------------------------------------------------------------------

    def take_screenshot(self) -> None:
        if not self.path:
            self.status.emit("No hay archivo activo.")
            return
        img = capture_stage(self.stage)
        if img is None:
            self.status.emit("No hay imagen para capturar.")
            return
        try:
            path = save_capture(img, self.settings.capture_dir())
        except OSError as exc:
            self.status.emit(str(exc))
            return
        logging.info("Captura guardada en %s", path)
        self.status.emit(f"Captura guardada: {path}")

    def shutdown(self) -> None:
        self.exit_fullscreen()
        self.player.stop()
