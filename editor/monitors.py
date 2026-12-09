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
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPalette, QPen, QPixmap, QTransform
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSlider, QToolButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from pyedit import budget, easycap, hardware, motion, probe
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
from .sync_logic import (PlayClock, audio_slew, display_rate, tick_interval_ms, fit_rect, needs_seek, overlay_origin, playback_window,
                         qt_color_name, scaled_font_px, to_ms)
from .timeline_logic import fmt_tc
from . import monitor_logic as ml
from pyedit.framesrv import PREROLL_FRAMES, PREROLL_TIMEOUT_S, FrameServer, frame_size, preview_scale
from pyedit.scrubcache import ScrubCache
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


def save_capture(img: QImage, folder: str, prefix: str = "catcinema_fotograma") -> str:
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{prefix}_{os.urandom(4).hex()}.png")
    if not img.save(path, "PNG"):
        raise OSError(f"No pude guardar la captura en {path}")
    return path


# Alrededor del cuadro de la secuencia (monitor de Programa): gris oscuro + un filo fino, para que se vea siempre dónde
# acaba la imagen que se exporta (el negro del video ya no se confunde con el fondo). En pantalla completa, negro.
STAGE_MATTE = "#1d1c23"
FRAME_EDGE = (255, 255, 255, 40)
# El visor se achica (no empuja): al agrandar la línea de tiempo el monitor cede imagen y sus controles quedan enteros.
STAGE_MIN_H = 54
SPLASH_FULL_H = 120                # por debajo, el aviso del visor vacío enseña solo su primera línea


class Stage(QWidget):
    """Pantalla del monitor: fondo, video, imagen fija, textos superpuestos y subtítulo. En el de Programa el cuadro de
    la secuencia va en negro sobre un fondo gris oscuro y con un filo fino (se ve dónde empieza y acaba la imagen)."""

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
        self.setMinimumSize(280, STAGE_MIN_H)
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(STAGE_MATTE if letterbox else "#000000"))
        self.setPalette(pal)
        self.setAutoFillBackground(not letterbox)        # el de Programa se pinta él mismo (fondo, cuadro y filo)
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
        self._splash_text = ""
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
        self.top_reserve = 0                                                     # franja libre arriba (barras)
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
        top = min(self.top_reserve, max(0, self.height() - 40))
        x, y, w, h = fit_rect(self._proj[0], self._proj[1], self.width(), self.height() - top)
        return QRect(int(x), int(y) + top, max(1, int(w)), max(1, int(h)))

    def paintEvent(self, event) -> None:
        if not self.letterbox:
            super().paintEvent(event)
            return
        full = self.isFullScreen()
        r = self.frame_rect()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#000000" if full else STAGE_MATTE))
        p.fillRect(r, QColor("#000000"))
        if not full:
            p.setPen(QPen(QColor(*FRAME_EDGE), 1))
            p.drawRect(r.adjusted(-1, -1, 0, 0))         # justo por fuera: no tapa ni un píxel de la imagen
        p.end()

    def set_top_reserve(self, px: int) -> None:
        """Deja libre una franja arriba (la barra de una herramienta) para que no tape la imagen."""
        if px != self.top_reserve:
            self.top_reserve = px
            self._relayout()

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
        self._front_pane()

    def show_image_frame(self, img: QImage) -> None:
        """Igual que show_frame, con una imagen ya hecha (la versión pequeña de la caché de arrastre)."""
        self.pane.setGeometry(self.frame_rect())
        self.pane.set_image(img)
        self._front_pane()

    def _front_pane(self) -> None:
        if not self.video.isHidden():                          # ventana nativa: taparía la imagen aunque esta suba
            self.video.hide()
        if self.pane.isHidden():                               # (isVisible es False con la pestaña detrás)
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
        for ch in self.children():                             # el gotero sigue encima aunque lleguen fotogramas
            if getattr(ch, "keep_on_top", False) and not ch.isHidden():
                ch.raise_()

    def hide_frame(self) -> None:
        if not self.pane.isHidden():
            self.pane.hide()
            if self._canvas_on:
                self.canvas.show()
                self.canvas.lower()
            self._overlay_key = None
            self._place_overlays()

    def frame_visible(self) -> bool:
        return self.pane.isVisible() and self.pane.has_image()

    def set_safe_margins(self, on: bool) -> None:
        self.safe.set_modes(on, self.safe.apps)
        self._raise_safe()

    def set_app_zones(self, on: bool) -> None:
        """Zonas que tapa la interfaz de las aplicaciones (solo se dibujan en secuencias verticales)."""
        self.safe.set_modes(self.safe.margins, on)
        self._raise_safe()

    def _raise_safe(self) -> None:
        if self.safe.isVisible():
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
        self._fit_splash()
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
        self.update()                                    # el fondo y el filo siguen al cuadro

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
        self._splash_text = text
        self._fit_splash()
        self.splash.show()

    def _fit_splash(self) -> None:
        """Visor bajo (la línea de tiempo se agrandó): solo la primera línea del aviso, nunca cortada a la mitad."""
        text = self._splash_text
        if self.height() < SPLASH_FULL_H and "<br>" in text:
            text = text.split("<br>", 1)[0]
        if self.splash.text() != text:
            self.splash.setText(text)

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

    def set_texts(self, clips: list, proj_w: int, proj_h: int, t: Optional[float] = None) -> None:
        """`t` (tiempo de la secuencia) anima los textos: pop de EasyCap y fundidos, como en el render."""
        self._texts = list(clips)
        self._proj = (proj_w, proj_h)
        self._text_t = t
        self._place_overlays()

    def _text_look(self, c) -> Tuple[float, float]:
        """(escala, opacidad) del texto en el instante actual."""
        t = getattr(self, "_text_t", None)
        if t is None:
            return 1.0, 1.0
        u = t - c.start
        anim = getattr(c, "anim", None) or {}
        return (round(easycap.scale_at(anim, u, c.duration), 3),
                round(easycap.alpha_at(anim, u, c.duration, c.fade_in, c.fade_out)
                      * motion.value_at(c, "opacity", min(max(u, 0.0), c.duration)), 3))

    def _text_motion(self, c) -> Tuple[float, float, float]:
        """(desplazamiento x, y como fracción del cuadro, escala) del texto: Controles del clip y seguimientos."""
        t = getattr(self, "_text_t", None)
        u = (t - c.start) if t is not None else 0.0
        return (round(motion.value_at(c, "pos_x", u), 5), round(motion.value_at(c, "pos_y", u), 5),
                round(motion.value_at(c, "scale", u) / 100.0, 4))

    def _place_overlays(self) -> None:
        if self.still.isVisible():
            return
        r = self.frame_rect()
        looks = [self._text_look(c) for c in self._texts]
        moves = [self._text_motion(c) for c in self._texts]
        key = (tuple((c.id, c.text, c.size, c.color, c.position, c.box, c.font, c.bold, c.italic) for c in self._texts),
               tuple(looks),
               tuple(moves),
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
            grow, alpha = looks[i]
            dx, dy, zoom = moves[i]
            px = max(4, int(round(scaled_font_px(c.size, self._proj[1], r.height()) * grow * zoom)))
            col = QColor(qt_color_name(c.color))
            if not col.isValid():
                col = QColor("white")
            ink = f"rgba({col.red()}, {col.green()}, {col.blue()}, {int(round(col.alpha() * alpha))})"
            bg = f"rgba(0, 0, 0, {int(round(128 * alpha))})" if c.box else "transparent"
            family = (c.font or "Arial").replace('"', "")
            lab.setStyleSheet(f"color: {ink}; background-color: {bg}; font-family: \"{family}\"; "
                              f"font-size: {px}px; font-weight: {'bold' if c.bold else 'normal'}; "
                              f"font-style: {'italic' if c.italic else 'normal'}; padding: {max(2, px // 4)}px;")
            lab.setText(c.text)
            lab.adjustSize()
            x, y = overlay_origin(c.position, r.width(), r.height(), lab.width(), lab.height())
            lab.move(int(r.x() + x + dx * r.width()), int(r.y() + y + dy * r.height()))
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


# La barra de los monitores: compacta para dejar el alto al visor (mismos controles, en dos filas finas).
BAR_ICON = 15                      # íconos de transporte y vista
PLAY_ICON = 16                     # reproducir / pausar: apenas mayor, sin agrandar la fila
BAR_MARGINS = (8, 2, 8, 3)         # dentro de la tarjeta
BAR_ROW_GAP = 2                    # entre sus dos filas
BAR_HOLDER = (6, 2, 6, 3)          # alrededor de la tarjeta
SOURCE_SHORT_H = (226, 240)        # Origen bajo: la tira de miniaturas se esconde por debajo y vuelve por encima


def _button(text: str, tip: str, slot, object_name: str = "", icon_name: str = "") -> QPushButton:
    b = QPushButton(text)
    if object_name:
        b.setObjectName(object_name)                       # antes del ícono: Reproducir lo lleva en blanco
    if icon_name:
        apply_icon(b, icon_name, text, BAR_ICON)
    b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: slot())
    return b


def _labeled(button: QPushButton, icon_name: str) -> QPushButton:
    """Botón con ícono Y nombre (el ícono no borra el texto)."""
    text = button.text()
    button.setProperty("icon_with_text", True)
    apply_icon(button, icon_name, text, 16)
    button.setText(text)
    return button


def _capsule(*widgets: QWidget) -> QFrame:
    """Agrupa botones que van juntos en una cápsula redondeada (marcas, transporte, Insertar | Sobrescribir…)."""
    box = QFrame()
    box.setObjectName("Capsule")
    box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    lay = QHBoxLayout(box)
    lay.setContentsMargins(2, 1, 2, 1)
    lay.setSpacing(0)
    for w in widgets:
        lay.addWidget(w)
    return box


def program_compact(width: int) -> Tuple[bool, bool, bool, bool]:
    """Qué esconde el monitor de Programa según su ancho: (volumen, duración total, captura y pantalla completa,
    levantar y extraer). Lo escondido conserva su atajo de teclado."""
    return width < 600, width < 500, width < 470, width < 400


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
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)     # el «grueso» de Windows va a saltos de ~16 ms
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)
        self.rate_hz = 30.0                     # imágenes por segundo que se enseñan (las de la secuencia)
        self._last_push = 0.0
        self._last_frame: Optional[int] = None
        controller.subscribe(self._on_event)

    def _setup_rate(self) -> None:
        """Los fps de la secuencia, sin pasar de la pantalla ni del tope del equipo."""
        screen = QGuiApplication.primaryScreen()
        hz = screen.refreshRate() if screen is not None else 60.0
        self.rate_hz = display_rate(self.c.project.fps, hz, budget.current().tier == budget.LIGHT)
        self.timer.setInterval(tick_interval_ms(self.rate_hz))
        self._last_push, self._last_frame = 0.0, None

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
        self._setup_rate()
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
                # solo cuando toca una imagen nueva: el MISMO fotograma que elige el visor (el más cercano; si aquí se
                # truncara y allí se redondeara, un tic algo tardío saltaría una imagen)
                fps = max(1.0, self.c.project.fps)
                frame = int(round(t * fps))
                now = time.monotonic()
                # tope de imágenes por segundo solo si llegan más de las que la pantalla enseña (120 fps en una
                # pantalla de 60 Hz, avance rápido J/L); a velocidad normal un tope fijo chocaba con el vaivén del
                # temporizador y se comía imágenes válidas
                capped = fps * abs(self.rate) > self.rate_hz * 1.05
                if frame != self._last_frame and (not capped or now - self._last_push >= 0.9 / self.rate_hz):
                    self._last_frame, self._last_push = frame, now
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
        self.title_label.hide()                              # la pestaña ya dice «Programa»: no repetirlo debajo
        self._compact = None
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
        self._audio_src: Dict[str, str] = {}

        self.lbl_tc = TimecodeField("00:00:00:00")
        self.lbl_tc.setFixedWidth(108)
        self.lbl_tc.typed.connect(self._on_typed_time)
        self.lbl_tc.scrub_started.connect(self._begin_tc_scrub)
        self.lbl_tc.scrubbed.connect(self._tc_scrub)
        self._scrub_base = 0.0
        self.res_factor = 1.0
        self.lbl_total = QLabel("/ 00:00:00:00")
        self.lbl_total.setObjectName("Hint")
        self.btn_play = _button("▶", "Reproducir / pausar (Espacio)", self.engine.toggle, "PlayButton", "play")
        apply_icon(self.btn_play, "play", "▶", PLAY_ICON)
        self.btn_mute = _button("♪", "Silenciar (M)", self.toggle_mute, "MuteButton", "volume")
        self.btn_mute.setFixedWidth(28)
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(int(self.master_volume * 100))
        self.vol.setFixedWidth(72)
        self.vol.valueChanged.connect(self._on_volume)

        self.lbl_rate = QLabel("")
        self.lbl_rate.setObjectName("Hint")
        self.btn_proxy = QToolButton()
        self.btn_proxy.setObjectName("Tool")
        self.btn_proxy.setText("Proxy")
        self.btn_proxy.setStyleSheet("font-size: 11px; padding: 1px 6px;")      # texto, no icono: el 15 px de #Tool es enorme
        self.btn_proxy.setCheckable(True)
        self.btn_proxy.setToolTip("Alternar proxies: vista previa ligera de los videos (la exportación usa los originales)")
        self.btn_proxy.clicked.connect(lambda checked=False: self.proxy_toggled.emit(self.btn_proxy.isChecked()))

        # Igual que el monitor de Origen: todos los controles en una barra-tarjeta y lo que va junto, en cápsulas.
        # Arriba: tiempo, transporte centrado y duración. Abajo: marcas, levantar/extraer, vista, captura y sonido.
        bar = QFrame()
        bar.setObjectName("TransportBar")
        bar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        bar_lay = QVBoxLayout(bar)
        bar_lay.setContentsMargins(*BAR_MARGINS)
        bar_lay.setSpacing(BAR_ROW_GAP)
        left = QHBoxLayout()
        left.setSpacing(8)
        left.addWidget(self.lbl_tc)
        left.addWidget(self.lbl_rate)
        left.addStretch()
        right = QHBoxLayout()
        right.addStretch()
        right.addWidget(self.lbl_total)
        row1 = QHBoxLayout()
        row1.setSpacing(4)
        row1.addLayout(left, 1)
        row1.addWidget(_button("⇤", "Ir al corte anterior (↑)", self.prev_edit, "Transport", "prev_edit"))
        row1.addWidget(_button("◂", "Un fotograma atrás (←)", lambda: self.step_frames(-1), "Transport", "step_back"))
        row1.addWidget(self.btn_play)
        row1.addWidget(_button("▸", "Un fotograma adelante (→)", lambda: self.step_frames(1), "Transport", "step_fwd"))
        row1.addWidget(_button("⇥", "Ir al corte siguiente (↓)", self.next_edit, "Transport", "next_edit"))
        row1.addLayout(right, 1)
        bar_lay.addLayout(row1)
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        row2.addWidget(_capsule(_button("⟦", "Marcar entrada de la secuencia (I)", self.c.set_seq_in, "Transport", "mark_in"),
                                _button("⟧", "Marcar salida de la secuencia (O)", self.c.set_seq_out, "Transport", "mark_out")))
        self.edit_capsule = _capsule(
            _button("⤒", "Levantar: borra lo marcado entre I y O y deja el hueco (;)", self._lift, "Transport", "lift"),
            _button("⤓", "Extraer: borra lo marcado entre I y O y cierra el hueco (')", self._extract, "Transport", "extract"))
        row2.addWidget(self.edit_capsule)
        row2.addStretch()
        self.view_tools = _capsule(self.btn_proxy)           # controles directos y ⚙ se añaden delante (más abajo)
        row2.addWidget(self.view_tools)
        row2.addStretch()
        self.view_capsule = _capsule(_button("▣", "Exportar fotograma (Ctrl+Shift+E)", self.take_screenshot, "Transport", "camera"),
                                     _button("⛶", "Pantalla completa (Ctrl+`)", self.toggle_fullscreen, "Transport", "fullscreen"))
        row2.addWidget(self.view_capsule)
        row2.addWidget(_capsule(self.btn_mute, self.vol))
        bar_lay.addLayout(row2)
        holder = QHBoxLayout()
        holder.setContentsMargins(*BAR_HOLDER)
        holder.addWidget(bar)
        self.root.addLayout(holder)

        self.btn_handles = QToolButton()
        self.btn_handles.setObjectName("Tool")
        self.btn_handles.setCheckable(True)
        self.btn_handles.setChecked(True)
        self.btn_handles.setToolTip("Controles directos: mover, escalar, girar y mover el punto de anclaje del clip "
                                    "seleccionado sobre el monitor")
        apply_icon(self.btn_handles, "transform", "▢", BAR_ICON)
        self.btn_handles.toggled.connect(lambda on: self.transform.set_enabled(on))
        self.view_tools.layout().insertWidget(0, self.btn_handles)

        self.btn_view = QToolButton()                        # ajustes del monitor: márgenes seguros, bucle, resolución
        self.btn_view.setObjectName("Tool")
        self.btn_view.setText("⚙")
        self.btn_view.setToolTip("Ajustes del monitor: márgenes seguros, reproducir en bucle y resolución de reproducción")
        self.btn_view.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        apply_icon(self.btn_view, "settings", "⚙", BAR_ICON)
        self.view_menu = QMenu(self.btn_view)
        self.act_safe = self.view_menu.addAction("Márgenes seguros")
        self.act_safe.setCheckable(True)
        self.act_safe.toggled.connect(self.stage.set_safe_margins)
        self.act_zones = self.view_menu.addAction("Zonas que tapan las apps (videos verticales)")
        self.act_zones.setCheckable(True)
        self.act_zones.setToolTip("En Shorts, Reels y TikTok la interfaz tapa arriba, los botones de la derecha y la "
                                  "parte de abajo: deja caras y textos fuera de las zonas rojas.")
        self.act_zones.toggled.connect(self.stage.set_app_zones)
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
        self.view_tools.layout().insertWidget(1, self.btn_view)

        # ---- servidor de fotogramas (el reproductor nuevo: una sola superficie, fotogramas compuestos por FFmpeg) ----
        self.frame_mode = str(settings.get("playback_engine", "frames")) == "frames"
        plan = budget.current()                    # caché y fotogramas por delante según el equipo
        self.fs = FrameServer(notify=self.frames_arrived.emit, budget=plan.frame_cache_mb << 20,
                              on_error=self.frames_failed.emit)
        self.fs.lead = plan.lead_frames
        # caché de arrastre: la secuencia entera en pequeño, para que mover el cabezal enseñe la imagen al instante
        self.scrub = ScrubCache(budget=min(160, max(32, plan.frame_cache_mb // 2)) << 20,
                                source=lambda: self.fs.project)
        self._scrub_data: Optional[bytes] = None
        self._rev = 0                              # sube cuando cambia el proyecto (la caché de fotogramas deja de valer)
        self._fs_key: Optional[Tuple[int, float, int]] = None
        self._fs_rev = 0
        self._drag = False                         # arrastrando controles directos: se usa el lienzo rápido de siempre
        self._held = False                         # precarga: el reloj espera a que haya fotogramas listos
        self._preroll_deadline = 0.0
        self._last_restart = 0.0
        self._fs_failures = 0
        self._shown_exact: Optional[int] = None
        self._live: Optional[dict] = None           # arrastre de escala/posición/giro/opacidad pintado en vivo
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
            if not self._live_drag_step():           # no se puede pintar en vivo: se recompone lo arrastrado
                self._rev += 1
        if event in ("playhead", "project", "drag"):
            self.sync()
        if event in ("project", "title"):
            self._update_total()

    def _on_play_state(self, playing: bool) -> None:
        apply_icon(self.btn_play, "pause" if playing else "play", "❚❚" if playing else "▶", PLAY_ICON)
        self.scrub.pause(playing or not self.frame_mode)   # al reproducir no se compone nada en segundo plano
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
        self._shown_exact = None                   # lo que se ve es de antes del cambio: el fotograma nuevo debe mostrarse al llegar
        clone = proj.clone()
        for c in clone.clips:
            if c.kind == "video":
                c.path = self.proxy_resolver(c.path)          # con proxies activados se compone con los ligeros
        self.fs.configure(clone, scale, self._fs_rev)
        self.scrub.touch(clone)                    # solo se rehace lo que cambió, cuando dejas de editar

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

    def _playback_decode(self) -> List[str]:
        """La GPU decodifica al reproducir solo si hay material pesado (4K, H.265, 60 fps…): NVDEC en NVIDIA,
        D3D11VA en AMD / Intel. Los proxies y el material ligero van por la CPU (arranca antes y le sobra)."""
        mode = str(self.settings.get("playback_decode", "auto"))
        profile = hardware.get_profile()
        if mode == "cpu" or profile is None or not profile.hw_decode():
            return []
        infos = []
        for c in self.c.project.clips:
            if c.kind == "video" and c.path and self.proxy_resolver(c.path) == c.path:   # con proxy: ya es ligero
                try:
                    infos.append(self.c.info(c.path))
                except Exception:                                    # noqa: BLE001 - un archivo que falta
                    continue
        return hardware.playback_decode_args(profile, infos, mode)

    def _lead_frames(self) -> int:
        """Fotogramas que la reproducción prepara por delante: el mismo margen en TIEMPO a cualquier fps (a 60 fps el
        doble que a 30), sin pasar de la mitad de la caché de fotogramas."""
        plan = budget.current()
        fps = max(1.0, self.c.project.fps)
        lead = int(plan.lead_frames * max(1.0, fps / 30.0))
        fw, fh = frame_size(self.c.project, self.fs.scale)
        fit = (plan.frame_cache_mb << 20) // max(1, 2 * fw * fh * 3)
        return int(max(8, min(lead, fit)))

    def _begin_stream(self) -> None:
        self._ensure_configured()
        self.fs.stream_hwaccel = self._playback_decode()
        n = self._frame_no(self.c.playhead)
        self.fs.start_stream(n, self._lead_frames())
        self._last_restart = time.monotonic()
        if self.engine.playing:
            self.engine.clock.hold()                           # precarga: el reloj espera a los primeros fotogramas
            self.engine.clock.seek(self.c.playhead)            # ...en el fotograma donde arrancó (preparar FFmpeg tarda unos ms)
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
        if not self.frame_mode:
            return
        n = self._frame_no(self.c.playhead)
        if self._shown_exact != n:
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
        self.scrub.pause(not on)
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
        if self._live is not None:                  # arrastrando un valor: se sigue pintando en vivo...
            if not exact or self._fs_rev == self._live["rev"]:
                return exact
            self._end_live()                        # ...hasta que llega el fotograma exacto del valor final
        if f is None:
            near = self.fs.nearest(n, 2)            # uno o dos fotogramas al lado: casi lo mismo, y nítido
            f = near[1] if near is not None else None
        if f is None and not self.engine.playing and self._show_scrub(n):
            return False                            # al arrastrar: la versión pequeña, al instante
        if f is None:
            near = self.fs.nearest(n, max(2, int(self.c.project.fps)))
            f = near[1] if near is not None else None
        if f is None and not self.engine.playing and self.fs.latest is not None:
            f = self.fs.latest[1]                   # al arrastrar: lo último que llegó, aunque sea de un poco antes
        if f is None:
            if not self.stage.frame_visible():
                self.stage.show_black()
            return False
        self.stage.show_frame(f.data, f.w, f.h)
        self._shown_exact = n if exact else None
        self._scrub_data = None
        return exact

    def _show_scrub(self, n: int) -> bool:
        """Enseña la imagen de la caché de arrastre para el fotograma n (si ya está hecha)."""
        data = self.scrub.get(n / max(1.0, self.c.project.fps))
        if not data:
            return False
        if data is not self._scrub_data:            # la misma imagen que ya se ve: nada que hacer
            img = QImage.fromData(data, "JPG")
            if img.isNull():
                return False
            self.stage.show_image_frame(img)
            self._scrub_data = data
        self._shown_exact = None                    # el fotograma nítido la sustituye en cuanto llega
        return True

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
        if self._live is not None and (playing or n != self._live["n"]):
            self._end_live()
        self.fs.set_playhead(n)
        self.scrub.set_focus(t)
        self._display(n)
        if playing:
            now = time.monotonic()
            if not self._held and now - self._last_restart > 2.0:
                fps = max(1.0, proj.fps)
                behind = n > self.fs.stream_end() + int(fps)           # FFmpeg no da abasto: salta al cabezal
                before = n < self.fs.stream_start() - 1 and not self.fs.get(n)   # el usuario saltó hacia atrás
                if behind or before or not self.fs.stream_alive():
                    if n < int(proj.duration * fps) - 1:
                        self.fs.start_stream(n, self._lead_frames())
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
        if self.frame_mode and self._sync_frames(t, playing):
            self._sync_audio(st, playing and not self._held)
            return
        self.stage.hide_frame()
        pv = self._preview_for(t)
        if pv is not None:
            self._sync_preview(pv, t, playing)
            self._sync_audio(st, playing)
            return
        self._sync_visual(st, playing)
        self.stage.set_texts(st.texts, proj.width, proj.height, t)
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

    # ---- arrastrar escala, posición, giro u opacidad: en vivo, sin esperar a FFmpeg ---------------------------

    LIVE_KINDS = ("video", "image", "nest")
    _VISUAL = ("video", "image", "text", "nest", "adjust")

    def _live_drag_step(self) -> bool:
        """Mientras arrastras un valor de movimiento del clip, el fotograma que ya se ve se transforma igual que el
        clip (instantáneo); al soltar llega el exacto. Solo cuando ese clip es lo único que se ve en ese instante (si
        hay más capas, se recompone de verdad). Devuelve False si no se puede pintar en vivo."""
        if not self.frame_mode or self.engine.playing:
            return False
        n = self._frame_no(self.c.playhead)
        lv = self._live if self._live is not None else self._begin_live(n)
        if lv is None:
            return False
        clip = self.c.project.clip(lv["id"])
        if (clip is None or lv["n"] != n or len(self.c.project.clips) != lv["count"]
                or self._still_part(clip) != lv["rest"]):
            self._end_live()
            return False
        q = self._clip_transform(clip, lv)
        if q is None:
            self._end_live()
            return False
        op = motion.value_at(clip, "opacity", self.c.playhead - clip.start)
        self.stage.pane.set_live(lv["inv"] * q, op / lv["op"] if lv["op"] > 1e-3 else 1.0)
        return True

    @staticmethod
    def _still_part(clip) -> dict:
        """Lo del clip que el arrastre en vivo no sabe pintar (todo menos movimiento y opacidad)."""
        from dataclasses import asdict
        d = asdict(clip)
        d.pop("motion", None)
        d.pop("opacity", None)
        return d

    def _begin_live(self, n: int) -> Optional[dict]:
        sel = self.c.inspected_clip()
        base = self.fs.project
        if (sel is None or sel.kind not in self.LIVE_KINDS or base is None or self._shown_exact != n
                or not self.stage.frame_visible()):
            return None
        t = self.c.playhead
        before = base.clip(sel.id)
        if before is None or before.trans_in or before.trans_out:
            return None
        active = [c for c in base.clips if c.kind in self._VISUAL and c.enabled and base.track_active(c.track)
                  and c.start - 1e-6 <= t < c.end - 1e-6]
        if [c.id for c in active] != [before.id]:
            return None                             # hay más capas: moverlo todo junto no sería lo que se exporta
        W, H = base.width, base.height
        if before.kind == "nest":
            lw, lh = float(W), float(H)
        else:
            try:
                info = self.c.info(before.path)
                lw, lh = th.fit_size(info.width, info.height, W, H)
            except Exception:                       # noqa: BLE001
                return None
        lv = {"id": before.id, "n": n, "rev": self._fs_rev, "lw": lw, "lh": lh, "count": len(base.clips),
              "rest": self._still_part(before),
              "op": motion.value_at(before, "opacity", t - before.start)}
        q0 = self._clip_transform(before, lv)
        if q0 is None:
            return None
        inv, ok = q0.inverted()
        if not ok:
            return None
        lv["inv"] = inv
        self._live = lv
        return lv

    def _clip_transform(self, clip, lv: dict) -> Optional[QTransform]:
        pane = self.stage.pane
        proj = self.c.project
        g = th.Geometry(0.0, 0.0, max(pane.width(), 1), max(pane.height(), 1), proj.width, proj.height)
        pr = th.paint_params(motion.transform_at(clip, self.c.playhead - clip.start), g, lv["lw"], lv["lh"])
        if abs(pr.sx) < 1e-4 or abs(pr.sy) < 1e-4:
            return None
        q = QTransform()
        q.translate(pr.tx, pr.ty)
        q.rotate(pr.rot)
        q.scale(pr.sx, pr.sy)
        q.translate(-pr.ax, -pr.ay)
        return q

    def _end_live(self) -> None:
        if self._live is not None:
            self._live = None
            self.stage.pane.set_live(None)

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
        return params, motion.value_at(vis, "opacity", tl) * motion_preview.fade_alpha(vis, tl), static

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
        """Resolución de reproducción: menos píxeles en el fotograma exacto que se renderiza en pausa."""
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

    def _still_width(self) -> int:
        return ml.still_width(self.stage.width(), self.res_factor, budget.current().preview_cap)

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

    def _audio_player(self, track: str) -> Tuple[QMediaPlayer, QAudioOutput]:
        if track not in self._audio:
            player = QMediaPlayer(self)
            out = QAudioOutput(self)
            player.setAudioOutput(out)
            self._audio[track] = (player, out)
        return self._audio[track]

    def _sync_audio(self, st, playing: bool) -> None:
        by_track = {}
        for cue in st.audio:                                  # un reproductor por pista (o por pista de un anidado)
            by_track[cue.key or cue.clip_id] = cue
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
        self._follow_audio(by_track, playing)

    def _follow_audio(self, by_track, playing: bool) -> None:
        """El audio manda: el reproductor tarda unos ms en arrancar, así que el reloj (y con él la imagen) se acerca
        poco a poco a lo que de verdad suena. Imagen y sonido quedan a la par sin tirones."""
        clock = self.engine.clock
        if not playing or self._held or self._shuttling or not clock.running or clock.held:
            return
        errs = []
        for key, cue in by_track.items():
            player, _ = self._audio[key]
            if player.playbackState() == QMediaPlayer.PlaybackState.PlayingState and player.position() > 0:
                errs.append((player.position() / 1000.0 - cue.position) / max(cue.speed, 0.01))
        if errs:
            step = audio_slew(sorted(errs)[len(errs) // 2])
            if step:
                clock.nudge(step)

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

    def resizeEvent(self, event) -> None:
        """Panel estrecho (p. ej. la columna del espacio Vertical): primero se esconde la barra de volumen (el silencio
        queda), luego la duración total y, al final, captura/pantalla completa y levantar/extraer, que siguen con su
        atajo. Así nada se encima."""
        super().resizeEvent(event)
        compact = program_compact(event.size().width())
        if compact != self._compact:
            self._compact = compact
            self.vol.setVisible(not compact[0])
            self.lbl_total.setVisible(not compact[1])
            self.view_capsule.setVisible(not compact[2])
            self.edit_capsule.setVisible(not compact[3])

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
        self.scrub.shutdown()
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
        p.fillRect(int(a), self.height() - 5, max(1, int(b - a)), 4, QColor(155, 107, 255, 200))
        p.setPen(QPen(QColor("#a884ff"), 2))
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
    scrub_frames = Signal()                                    # el servidor de fotogramas del arrastre entregó uno

    def __init__(self, settings: Settings, lists: UserLists, parent=None, cache: Optional[MediaCache] = None,
                 theme: str = ""):
        super().__init__("Origen", letterbox=False, parent=parent)
        self.title_label.hide()                              # el nombre del medio va en la pestaña: «Origen: video.mp4»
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
        # Arrastrar por la tira: el reproductor de Qt no da abasto pidiéndole un salto por cada movimiento (en H.265
        # o 4K solo enseñaba la imagen al soltar). Mientras arrastras, las imágenes salen del mismo motor que el visor
        # de Programa (versión pequeña al instante + fotograma nítido); al soltar, el reproductor retoma ahí.
        self._sfs: Optional[FrameServer] = None
        self._scache: Optional[ScrubCache] = None
        self._sproj = None
        self._sproj_path: Optional[str] = None
        self._srev = 0
        self._scrub_t: Optional[float] = None
        self._scrub_img: Optional[bytes] = None
        self._was_playing = False
        self._handoff_timer = QTimer(self)
        self._handoff_timer.setSingleShot(True)
        self._handoff_timer.timeout.connect(self._scrub_safety)
        self._hold_ms: Optional[int] = None                    # al soltar: la imagen se queda hasta que el reproductor llega
        self._hold_tries = 0                                   # veces que se le volvió a pedir el cuadro al reproductor
        self._open_frames = 0                                  # cuadros que trajo el reproductor desde que se abrió
        self._open_tries = 0

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.audio.setVolume(settings.volume())
        self.player.setVideoOutput(self.stage.video)
        try:
            self.stage.video.videoSink().videoFrameChanged.connect(self._on_player_frame)
        except Exception:                                                        # noqa: BLE001
            logging.exception("Origen: no pude escuchar los cuadros del reproductor")
        self.stage.show_splash("<b>Origen</b><br><br>"
                               "Doble clic en un clip del panel <i>Proyecto</i> para verlo aquí")

        # --- barra de tiempo
        self.lbl_cur = QLabel("00:00")
        self.lbl_cur.setObjectName("Timecode")
        self.lbl_total = QLabel("00:00")
        self.lbl_total.setObjectName("Hint")
        self._compact: Optional[Tuple[bool, ...]] = None
        self._short = False                                 # panel bajo: sin la tira de miniaturas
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
        if cache is not None:
            self.strip = MediaStrip(cache, theme or str(settings.get("theme")))
            self.strip.seek_requested.connect(self._strip_seek)
            self.strip.scrub_started.connect(self._scrub_begin)
            self.strip.scrub_ended.connect(self._strip_released)
            self.strip.marks_changed.connect(self._strip_marks)
            self.slider.hide()
            timeline.addWidget(self.strip, 1)
        else:
            timeline.addWidget(self.slider, 1)
        self.root.addLayout(timeline)

        # --- transporte
        self.btn_mode = _button("Normal", "Modo de reproducción (Normal / Repetir / Aleatorio)", self.cycle_mode)
        self.btn_play = _button("▶", "Reproducir / pausar (Espacio)", self.toggle_play, "PlayButton", "play")
        apply_icon(self.btn_play, "play", "▶", PLAY_ICON)
        self.btn_mute = _button("♪", "Silenciar (M)", self.toggle_mute, "MuteButton", "volume")
        self.btn_mute.setFixedWidth(28)
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(int(settings.volume() * 100))
        self.vol.setMinimumWidth(40)
        self.vol.setMaximumWidth(70)
        self.vol.setFixedHeight(22)                         # misma altura que los botones de su cápsula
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

        # Todos los controles en una barra-tarjeta; lo que va junto, en cápsulas.
        # Arriba: tiempo actual, transporte centrado y duración. Abajo: marcas, arrastre, edición, captura y sonido.
        bar = QFrame()
        bar.setObjectName("TransportBar")
        bar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        bar_lay = QVBoxLayout(bar)
        bar_lay.setContentsMargins(*BAR_MARGINS)
        bar_lay.setSpacing(BAR_ROW_GAP)
        self.lbl_marks = QLabel("")
        self.lbl_marks.setObjectName("Hint")
        left = QHBoxLayout()
        left.setSpacing(8)
        left.addWidget(self.lbl_cur)
        left.addWidget(self.lbl_marks)
        left.addStretch()
        right = QHBoxLayout()
        right.addStretch()
        right.addWidget(self.lbl_total)
        row1 = QHBoxLayout()
        row1.setSpacing(4)
        row1.addLayout(left, 1)
        row1.addWidget(_button("◂", "Atrás 5 segundos (←)", lambda: self.seek_relative(-5000), "Transport", "step_back"))
        row1.addWidget(self.btn_play)
        row1.addWidget(_button("▸", "Adelante 5 segundos (→)", lambda: self.seek_relative(5000), "Transport", "step_fwd"))
        row1.addLayout(right, 1)
        bar_lay.addLayout(row1)

        # arrastrar a la línea de tiempo: solo el video, solo el audio (o ambos: mantén el clic sobre la pantalla)
        self.drag_video = DragHandle("video", self.drag_payload, self._drag_colors)
        apply_icon(self.drag_video, "film", "V", 18)
        self.drag_video.setToolTip("Arrastra a la línea de tiempo SOLO el video (con las marcas de entrada/salida)")
        self.drag_audio = DragHandle("audio", self.drag_payload, self._drag_colors)
        apply_icon(self.drag_audio, "music", "A", 18)
        self.drag_audio.setToolTip("Arrastra a la línea de tiempo SOLO el audio (con las marcas de entrada/salida)")
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        row2.addWidget(_capsule(_button("⟦", "Marcar entrada (I)", self.mark_in, "Transport", "mark_in"),
                                _button("⟧", "Marcar salida (O)", self.mark_out, "Transport", "mark_out"),
                                _button("✕", "Borrar marcas de entrada y salida", self.clear_marks, "Transport", "clear_marks")))
        row2.addWidget(_capsule(self.drag_video, self.drag_audio))
        row2.addStretch()
        self.btn_insert = _labeled(_button("Insertar", "Insertar en el cabezal empujando lo que sigue (,)",
                                           lambda: self._request_insert(True), "SegButton"), "insert")
        self.btn_overwrite = _labeled(_button("Sobrescribir", "Sobrescribir en el cabezal (.)",
                                              lambda: self._request_insert(False), "SegButton"), "overwrite")
        for b in (self.btn_insert, self.btn_overwrite):
            b.setMinimumWidth(36)                          # el panel puede estrecharse: el nombre se oculta solo
        self.edit_capsule = _capsule(self.btn_insert, self.btn_overwrite)
        row2.addWidget(self.edit_capsule)
        row2.addStretch()
        self.view_capsule = _capsule(_button("▣", "Exportar fotograma", self.take_screenshot, "Transport", "camera"),
                                     _button("⛶", "Pantalla completa (Ctrl+`)", self.toggle_fullscreen, "Transport", "fullscreen"))
        row2.addWidget(self.view_capsule)
        row2.addWidget(_capsule(self.btn_mute, self.vol, self.btn_more))
        bar_lay.addLayout(row2)
        holder = QHBoxLayout()
        holder.setContentsMargins(*BAR_HOLDER)
        holder.addWidget(bar)
        self.root.addLayout(holder)

        self.stage.toggle_play.connect(self.toggle_play)
        self.stage.grab_requested.connect(self._grab_drag)
        self._update_drag_state()
        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.mediaStatusChanged.connect(self._on_media_status)
        self.player.errorOccurred.connect(self._on_error)

    def resizeEvent(self, event) -> None:
        """Panel estrecho: primero se esconde el resumen de marcas, luego la barra de volumen (el silencio queda).
        Panel bajo (la línea de tiempo se agrandó): se esconde la tira de miniaturas y los controles quedan enteros."""
        super().resizeEvent(event)
        h = event.size().height()
        short = h < SOURCE_SHORT_H[1] if self._short else h < SOURCE_SHORT_H[0]
        if short != self._short:
            self._short = short
            (self.strip if self.strip is not None else self.slider).setVisible(not short)
        w = event.size().width()
        compact = (w < 700, w < 540, w < 670, w < 500)
        if compact != self._compact:
            self._compact = compact
            self.lbl_marks.setVisible(not compact[0])
            self.vol.setVisible(not compact[1])
            self.view_capsule.setVisible(not compact[3])          # captura y pantalla completa: siguen con su atajo
            self.btn_insert.setText("" if compact[2] else "Insertar")         # muy estrecho: solo los íconos
            self.btn_overwrite.setText("" if compact[2] else "Sobrescribir")

    # ---- cola (la lista Medios) ------------------------------------------------------------

    def set_queue(self, paths: List[str]) -> None:
        self.queue = list(paths)
        self.index = self.queue.index(self.path) if self.path in self.queue else -1

    # ---- cargar un archivo --------------------------------------------------------------------

    def load(self, path: str, seek_ms: Optional[int] = None) -> None:
        path = os.path.abspath(path)
        if self._scache is not None and path != self._sproj_path:
            self._scache.shutdown()                            # la caché de arrastre era del medio anterior
            self._scache, self._sproj, self._sproj_path = None, None, None
        self._handoff_timer.stop()
        self._hold_ms = None
        self._hold_tries = 0
        self._open_frames = 0
        self._open_tries = 0
        self._scrub_t = None
        self._scrub_img = None
        self._reparent_hold = False
        self._open_seek = None
        self.stage.hide_frame()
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
            if not is_audio_file(path) and self._streams[0] and self.strip is not None:
                QTimer.singleShot(1200, lambda p=path: self._scrub_warm(p))    # la versión pequeña, de fondo
            if self.settings.get("source_auto_play", False):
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
        """Menú «⋯»: lo que no cabe en el transporte principal."""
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
        if (self._hold_ms is not None and self._sproj is not None and self._scrub_t is not None
                and self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState
                and abs(pos - self._scrub_t * 1000) > 500.0 / max(1.0, self._sproj.fps)):
            self._scrub_t = pos / 1000.0                       # en pausa, otro salto (teclas, botones): imagen exacta
            self._scrub_show()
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
        self.lbl_cur.setText(fmt_time_ms(int(seconds * 1000)))
        if self.is_dragging and self._sproj is not None and self._sproj_path == self.path:
            self._scrub_t = max(0.0, seconds)
            if self.strip is not None:
                self.strip.set_position(self._scrub_t)
            self._scrub_show()
            return
        self.player.setPosition(int(seconds * 1000))

    def _scrub_begin(self) -> None:
        self.is_dragging = True
        if not self.path or is_image(self.path) or is_audio_file(self.path) or not self._streams[0]:
            return
        try:
            self._scrub_prepare()
        except Exception:                                     # noqa: BLE001 - sin el motor se arrastra como antes
            logging.exception("Origen: no pude preparar el arrastre")
            self._sproj = None
            return
        self._handoff_timer.stop()
        self._was_playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        if self._was_playing:
            self.player.pause()
        self._sfs.fast_scrub = True

    def _scrub_warm(self, path: str) -> None:
        """Prepara el arrastre del medio abierto (de fondo, con prioridad baja): al primer arrastre ya está."""
        if self.path != path or self.is_dragging:
            return
        try:
            self._scrub_prepare()
        except Exception:                                     # noqa: BLE001
            self._sproj = None

    def _scrub_prepare(self) -> None:
        if self._sproj_path == self.path and self._sproj is not None:
            return
        from pyedit.project import Project
        info = probe(self.path)
        if not info.has_video or info.width <= 0:
            raise ValueError("sin imagen")
        proj = Project(width=info.width, height=info.height, fps=info.fps if info.fps > 0 else 30.0)
        proj.insert_media(self.path, info, 0, 0.0)
        if self._sfs is None:
            self._sfs = FrameServer(notify=self.scrub_frames.emit, budget=96 << 20)
            self.scrub_frames.connect(self._on_scrub_frames)
        if self._scache is not None:
            self._scache.shutdown()
        self._scache = ScrubCache(budget=48 << 20, source=lambda: proj)
        dpr = self.devicePixelRatioF()
        target = min(budget.current().preview_cap, max(320, int(self.stage.width() * dpr)))
        self._srev += 1
        self._sfs.configure(proj, preview_scale(proj.width, target), self._srev)
        self._scache.touch(proj)
        self._sproj, self._sproj_path = proj, self.path

    def _scrub_paint(self, img: QImage) -> None:
        self.stage.show_image_frame(img)
        x, y, w, h = fit_rect(img.width(), img.height(), self.stage.width(), self.stage.height())
        self.stage.pane.setGeometry(QRect(int(x), int(y), max(1, int(w)), max(1, int(h))))

    def _scrub_show(self) -> None:
        """La imagen para el instante arrastrado: la nítida si ya está, si no la más cercana o la pequeña."""
        if self._scrub_t is None or self._sproj is None or self._sfs is None:
            return
        fps = max(1.0, self._sproj.fps)
        n = min(int(round(self._scrub_t * fps)), max(0, int(self._sproj.duration * fps) - 1))
        frame = self._sfs.get(n)
        if frame is None:
            self._sfs.request(n)
            near = self._sfs.nearest(n, 2)
            frame = near[1] if near else None
        if frame is not None:
            if frame.data is not self._scrub_img:
                self._scrub_paint(QImage(frame.data, frame.w, frame.h, 3 * frame.w, QImage.Format.Format_RGB888).copy())
                self._scrub_img = frame.data
            return
        small = self._scache.get(self._scrub_t) if self._scache is not None else None
        if small:
            if small is not self._scrub_img:
                img = QImage.fromData(small, "JPG")
                if not img.isNull():
                    self._scrub_paint(img)
                    self._scrub_img = small
            return
        near = self._sfs.nearest(n, int(fps)) or self._sfs.latest   # arrastre muy rápido: lo último que llegó
        if near and near[1].data is not self._scrub_img:
            f = near[1]
            self._scrub_paint(QImage(f.data, f.w, f.h, 3 * f.w, QImage.Format.Format_RGB888).copy())
            self._scrub_img = f.data

    def _on_scrub_frames(self) -> None:
        if self._scrub_t is not None and (self.is_dragging or self._hold_ms is not None):
            self._scrub_show()                                 # también tras soltar: llega la imagen nítida

    def _strip_released(self) -> None:
        self.is_dragging = False
        if self._sfs is not None:
            self._sfs.fast_scrub = False
        if self._scrub_t is None:
            return
        ms = int(self._scrub_t * 1000)
        self._hold_ms = ms
        self._hold_tries = 0
        self._scrub_show()                                     # se queda el fotograma exacto donde soltaste
        # El video es una ventana nativa y siempre se pinta encima de la imagen fija: no se vuelve a mostrar hasta que
        # el reproductor tenga el cuadro de donde soltaste (lo recibe igual estando oculto). Si no llega, se queda la
        # imagen exacta, nunca un cuadro negro.
        self.player.setPosition(ms)                            # el reproductor retoma justo ahí (con su sonido)
        self._handoff_timer.start(1500)                        # red de seguridad: se le vuelve a pedir si no respondió
        if self._was_playing:
            self.player.play()

    # ---- pantalla completa: el video nativo se rehace al cambiar de ventana ----------------------------

    def toggle_fullscreen(self) -> None:
        held = self._hold_for_reparent()
        super().toggle_fullscreen()
        self._after_reparent(held)

    def exit_fullscreen(self) -> None:
        if not self._fs:
            return
        held = self._hold_for_reparent()
        super().exit_fullscreen()
        self._after_reparent(held)

    def _hold_for_reparent(self) -> bool:
        """Antes de pasar el visor a pantalla completa (o de vuelta): el video nativo se rehace al cambiar de ventana y,
        en pausa, no llega otro cuadro que pintar. Mientras tanto se ve el cuadro actual como imagen, igual que en el
        monitor de Programa. Devuelve True si quedó una imagen puesta."""
        if (not self.path or is_image(self.path) or is_audio_file(self.path) or not self.stage.pane.isHidden()
                or self.is_dragging):
            return False
        try:
            img = self.stage.video.videoSink().videoFrame().toImage()
        except Exception:                                      # noqa: BLE001
            return False
        if img is None or img.isNull():
            return False
        self.stage.show_image_frame(img)
        return True

    def _after_reparent(self, held: bool) -> None:
        if not held:
            return
        self._reparent_hold = True
        self.stage.show_video()                                # el reproductor, debajo, recibe su cuadro
        self.stage.pane.setGeometry(self.stage.frame_rect())
        self.stage.pane.raise_()
        if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self.player.setPosition(self.player.position())    # pide el cuadro otra vez para la ventana nueva

    def _on_player_frame(self, frame) -> None:
        """El reproductor ya tiene el cuadro de donde soltaste: entonces (y no antes) se quita la imagen fija."""
        self._open_frames += 1
        if getattr(self, "_open_seek", None) is not None:
            QTimer.singleShot(0, self._seek_after_open)        # recién abierto: ya en pausa, ahora sí salta
        if getattr(self, "_reparent_hold", False) and self._hold_ms is None and not self.is_dragging:
            self._reparent_hold = False                        # tras la pantalla completa ya pinta el video nativo
            QTimer.singleShot(40, self._reparent_handoff)
            return
        if self._hold_ms is None or self.is_dragging:
            return
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        try:
            t = frame.startTime()
        except Exception:                                      # noqa: BLE001
            t = -1
        fps = self._sproj.fps if self._sproj is not None and self._sproj.fps > 0 else 30.0
        if playing or t < 0 or abs(t / 1000.0 - self.player.position()) <= 2500.0 / fps:   # (otro salto también vale)
            self._hold_ms = None
            QTimer.singleShot(40, self._scrub_handoff)         # deja que el widget pinte su cuadro primero

    def _scrub_safety(self) -> None:
        """Si el reproductor no avisó, se devuelve solo cuando de verdad tiene el cuadro de ese instante (si no, nunca a
        negro): se le vuelve a pedir unas veces y, mientras tanto, se queda la imagen exacta."""
        if self._hold_ms is None or self.is_dragging:
            return
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        if playing or self.stage.pane.isHidden() or self._sink_near(self._hold_ms):
            self._hold_ms = None
            self._scrub_handoff()
            return
        self._hold_tries += 1
        if self._hold_tries <= 3:
            self.player.setPosition(self._hold_ms)             # en pausa a veces no llega el cuadro: se pide otra vez
            self._handoff_timer.start(1500)

    def _sink_near(self, ms: int) -> bool:
        """¿El reproductor ya tiene un cuadro válido cerca de `ms`?"""
        try:
            frame = self.stage.video.videoSink().videoFrame()
            if not frame.isValid():
                return False
            t = frame.startTime()
        except Exception:                                      # noqa: BLE001
            return False
        fps = self._sproj.fps if self._sproj is not None and self._sproj.fps > 0 else 30.0
        return t >= 0 and abs(t / 1000.0 - ms) <= 2500.0 / fps

    def _reparent_handoff(self) -> None:
        if self._hold_ms is None and not self.is_dragging and self._scrub_t is None:
            self.stage.hide_frame()
            self.stage.show_video()

    def _scrub_handoff(self) -> None:
        if self.is_dragging:
            return
        self._handoff_timer.stop()
        self._hold_ms = None
        self._scrub_t = None
        self._scrub_img = None
        self.stage.show_video()                                # pinta al instante el cuadro que recibió estando oculto
        self.stage.hide_frame()

    def _strip_marks(self, a, b) -> None:
        self.marks.in_ms = None if a is None else int(a * 1000)
        self.marks.out_ms = None if b is None else int(b * 1000)
        self._refresh_marks(from_strip=True)

    def _on_duration(self, dur: int) -> None:
        self.lbl_total.setText(fmt_time_ms(dur))
        if self.strip is not None and dur > 0:
            self.strip.set_duration(dur / 1000.0)
        self._apply_pending()
        self._refresh_marks()

    def _apply_pending(self) -> None:
        """Recién cargado el medio: salta a donde se pidió (o a donde lo dejaste) y lo deja en pausa en ese cuadro.
        Solo cuando el reproductor ya lo tiene cargado: antes, el salto se pierde y se queda en 0."""
        dur = self.player.duration()
        if not (dur > 0 and self._pending and self.path):
            return
        if self.player.mediaStatus() not in (QMediaPlayer.MediaStatus.LoadedMedia,
                                             QMediaPlayer.MediaStatus.BufferingMedia,
                                             QMediaPlayer.MediaStatus.BufferedMedia):
            return
        kind, ms = self._pending
        self._pending = None
        if kind == "resume":
            ms = self.lists.resume_position(self.path, dur)
            if ms:
                self.status.emit(f"Reanudando desde: {fmt_time_ms(ms)}")
        path = self.path
        # fuera del aviso del reproductor (dentro de él, pausar y saltar se pierden)
        QTimer.singleShot(0, lambda: self._open_frame(path, ms))

    def _open_frame(self, path: str, ms: int) -> None:
        if path != self.path:
            return                                             # ya se abrió otro
        if self.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState:
            self.player.pause()                                # parado no pinta nada: en pausa enseña su cuadro
            if ms:
                self._open_seek = ms                           # el salto, cuando llegue ese primer cuadro
                QTimer.singleShot(1500, lambda: self._seek_after_open(path))   # por si no llega
            QTimer.singleShot(1200, lambda: self._open_check(path))
            return
        if ms:
            self.player.setPosition(ms)

    def _open_check(self, path: str) -> None:
        """Recién abierto: a veces el reproductor no trae su primer cuadro y el visor se quedaría en negro. Primero se
        le vuelve a pedir; si sigue sin llegar, se carga el archivo otra vez (rehace el reproductor), una sola vez."""
        if (path != self.path or self._open_frames > 0 or self.is_dragging or self._hold_ms is not None
                or self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState):
            return
        self._open_tries += 1
        if self._open_tries > 3:
            return
        ms = getattr(self, "_open_seek", None)
        if ms is None:
            ms = self.player.position()
        if self._open_tries == 2:                              # sigue sin cuadro: se vuelve a cargar el archivo
            self._open_seek = None
            self._pending = ("seek", ms)                       # al cargarse se pausa en su cuadro y se vuelve a mirar
            self.player.stop()
            self.player.setSource(QUrl())
            self.player.setSource(QUrl.fromLocalFile(path))
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState:
            self.player.pause()
        else:
            self.player.setPosition(ms)                        # pide el cuadro otra vez
        QTimer.singleShot(1200, lambda: self._open_check(path))

    def _seek_after_open(self, path: Optional[str] = None) -> None:
        ms = getattr(self, "_open_seek", None)
        if ms is None or (path is not None and path != self.path):
            return
        self._open_seek = None
        self.player.setPosition(ms)

    def _on_state(self, state) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        apply_icon(self.btn_play, "pause" if playing else "play", "❚❚" if playing else "▶", PLAY_ICON)

    def _on_media_status(self, status) -> None:
        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            self._apply_pending()
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            if self.mode == "Repetir":
                self.player.setPosition(0)
                self.player.play()
            elif self.mode == "Aleatorio":
                self.play_next()
            # Normal: se queda al final del clip (no salta solo al siguiente archivo ni suena nada más)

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
        self.lbl_marks.setText(f"{fmt_time_ms(a)} → {fmt_time_ms(b)} · {fmt_time_ms(max(0, b - a))}")
        self.lbl_marks.setToolTip(f"Entrada {fmt_time_ms(a)} · Salida {fmt_time_ms(b)} · Duración {fmt_time_ms(max(0, b - a))}")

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
        if self._scache is not None:
            self._scache.shutdown()
        if self._sfs is not None:
            self._sfs.shutdown()
