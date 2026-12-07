"""
Diálogos (Qt): exportar, ajustes, secuencia, información del medio, atajos y acerca de.

La exportación corre en un hilo aparte y se puede cancelar: la ventana nunca se congela.
Todo lo que decide qué exportar vive en export_logic / pyedit.project (sin Qt).
"""
from __future__ import annotations

import datetime
import logging
import os
from typing import Optional, Tuple

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QMessageBox,
                               QProgressBar, QPushButton, QScrollArea, QSlider, QSpinBox, QSplitter,
                               QTabWidget, QVBoxLayout, QWidget)

from pyedit import EditorError, RenderCancelled, render_project

from .controller import Controller
from pyedit import hardware
from pyedit.enhance import models
from pyedit.enhance import (ENGINES, POWER_MODES, PRESET_NAMES, PROFILES, TARGETS, EnhanceSettings, plan_for)
from pyedit.enhance.config import DENOISE_CHOICES, PROFILE_HELP, STAB_CHOICES, TEST_SECONDS
from . import enhance_logic as el
from .strip_widget import MediaStrip
from .export_queue import (CANCELLED, DONE, ENCODING, FAILED, ExportQueue)
from .export_widgets import CollapsibleSection
from pyedit.media import MediaCache
from pyedit.proxy import PROXY_HEIGHTS
from .export_logic import (unique_path, DEFAULT_PRESET, ENCODER_MODES, PRESETS, available_presets, encoder_label, output_size,
                           preset_options, render_options, suggest_output, CONTAINERS, DEFAULT_CONTAINER,
                           container_ext, with_extension)
from .studio_state import THEMES, Settings
from .timeline_logic import fmt_clock

APP_TITLE = "Cat Cinema Studio Pro"


# --------------------------------------------------------------------------
# Ajustes
# --------------------------------------------------------------------------

class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Configuración — {APP_TITLE}")
        self.resize(560, 560)
        self.settings = settings

        form = QFormLayout(self)

        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(int(settings.volume() * 100))
        form.addRow("Volumen inicial (%):", self.vol)

        self.folder = QLineEdit(str(settings.get("capture_folder", "")))
        self.folder.setPlaceholderText(settings.capture_dir())
        browse = QPushButton("Explorar…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.folder, 1)
        row.addWidget(browse)
        form.addRow("Carpeta de capturas:", row)

        self.theme = QComboBox()
        self.theme.addItems(list(THEMES))
        self.theme.setCurrentText(str(settings.get("theme")))
        form.addRow("Tema visual:", self.theme)

        self.auto_play = QCheckBox("Reproducir automáticamente al abrir un archivo en el monitor de origen")
        self.auto_play.setChecked(bool(settings.get("auto_play", True)))
        form.addRow("", self.auto_play)

        self.follow = QCheckBox("La línea de tiempo sigue al cabezal mientras se reproduce")
        self.follow.setChecked(bool(settings.get("follow_playhead", True)))
        form.addRow("", self.follow)

        self.encoder_mode = QComboBox()
        for key, label in ENCODER_MODES.items():
            self.encoder_mode.addItem(label, key)
        idx = self.encoder_mode.findData(str(settings.get("encoder_mode", "auto")))
        self.encoder_mode.setCurrentIndex(idx if idx >= 0 else 0)
        form.addRow("Exportación:", self.encoder_mode)
        self.proxy_height = QComboBox()
        for h in PROXY_HEIGHTS:
            self.proxy_height.addItem(f"{h}p", h)
        idx = self.proxy_height.findData(int(settings.get("proxy_height", 540)))
        self.proxy_height.setCurrentIndex(idx if idx >= 0 else 1)
        form.addRow("Tamaño de los proxies:", self.proxy_height)
        profile = hardware.get_profile(wait=3.0)
        self.hw_label = QLabel(profile.summary() if profile else "Detectando el hardware…")
        self.hw_label.setObjectName("Hint")
        self.hw_label.setWordWrap(True)
        form.addRow("Hardware:", self.hw_label)

        # ---- Mejora de video (reescalado): preferencias que se recuerdan entre proyectos ----------
        head = QLabel("Mejora de video (reescalado)")
        head.setObjectName("Hint")
        form.addRow(head)
        prefs = el.global_prefs(settings)
        self.enh_engine = QComboBox()
        for key, label in ENGINES.items():
            self.enh_engine.addItem(label, key)
        self.enh_engine.setCurrentIndex(max(0, self.enh_engine.findData(prefs.engine)))
        form.addRow("Motor predeterminado:", self.enh_engine)
        self.enh_profile = QComboBox()
        self.enh_profile.addItems(PROFILES)
        self.enh_profile.setCurrentText(prefs.profile)
        form.addRow("Perfil de IA predeterminado:", self.enh_profile)
        self.enh_weights = QLineEdit(str(settings.get("enhance_weights_dir", "")))
        self.enh_weights.setPlaceholderText("Carpeta con los modelos .pth (si está vacía se usa «weights»)")
        wbrowse = QPushButton("Explorar…")
        wbrowse.clicked.connect(self._browse_weights)
        wrow = QHBoxLayout()
        wrow.addWidget(self.enh_weights, 1)
        wrow.addWidget(wbrowse)
        form.addRow("Carpeta de modelos:", wrow)
        self.enh_power = QComboBox()
        self.enh_power.addItems(POWER_MODES)
        self.enh_power.setCurrentText(prefs.power)
        form.addRow("Modo de potencia:", self.enh_power)
        self.enh_temp = QSpinBox()
        self.enh_temp.setRange(70, 90)
        self.enh_temp.setSuffix(" °C")
        self.enh_temp.setValue(prefs.temp_limit)
        form.addRow("Pausar la GPU a:", self.enh_temp)
        self.enh_awake = QCheckBox("Evitar que el equipo se suspenda mientras exporta")
        self.enh_awake.setChecked(prefs.keep_awake)
        form.addRow("", self.enh_awake)
        self.enh_beep = QCheckBox("Avisar con un sonido al terminar")
        self.enh_beep.setChecked(prefs.beep)
        form.addRow("", self.enh_beep)
        self.enh_env = QLabel("")
        self.enh_env.setObjectName("Hint")
        self.enh_env.setWordWrap(True)
        check = QPushButton("Comprobar el motor")
        check.clicked.connect(self._check_engine)
        form.addRow(check, self.enh_env)

        buttons = QHBoxLayout()
        buttons.addStretch()
        save = QPushButton("Guardar")
        save.clicked.connect(self._save)
        cancel = QPushButton("Cancelar")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(save)
        buttons.addWidget(cancel)
        form.addRow(buttons)

    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Seleccionar carpeta de capturas")
        if path:
            self.folder.setText(path)

    def _browse_weights(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Carpeta con los modelos de IA (.pth)")
        if path:
            self.enh_weights.setText(path)

    def _gather_prefs(self) -> EnhanceSettings:
        es = EnhanceSettings(engine=self.enh_engine.currentData() or "ai", profile=self.enh_profile.currentText(),
                             power=self.enh_power.currentText(), temp_limit=self.enh_temp.value(),
                             keep_awake=self.enh_awake.isChecked(), beep=self.enh_beep.isChecked())
        return es.normalized()

    def _check_engine(self) -> None:
        self.enh_env.setText("Comprobando…")
        self.enh_env.repaint()
        models.set_weight_folders(el.weight_folders(self.settings, os.path.dirname(os.path.abspath(self.settings.path))))
        if self.enh_weights.text().strip():
            models.set_weight_folders([self.enh_weights.text().strip()] + models._weight_folders)
        self.enh_env.setText(el.environment_text(self._gather_prefs()))

    def _save(self) -> None:
        el.store_global_prefs(self.settings, self._gather_prefs())
        self.settings.set("enhance_weights_dir", self.enh_weights.text().strip())
        self.settings.update({
            "default_volume": self.vol.value() / 100.0,
            "capture_folder": self.folder.text().strip(),
            "theme": self.theme.currentText(),
            "auto_play": self.auto_play.isChecked(),
            "follow_playhead": self.follow.isChecked(),
            "encoder_mode": self.encoder_mode.currentData() or "auto",
            "proxy_height": self.proxy_height.currentData() or 540,
        })
        self.accept()


# --------------------------------------------------------------------------
# Secuencia: resolución y fps
# --------------------------------------------------------------------------

SEQUENCE_PRESETS = [
    ("Full HD 16:9 (1920×1080)", 1920, 1080),
    ("HD 16:9 (1280×720)", 1280, 720),
    ("4K UHD 16:9 (3840×2160)", 3840, 2160),
    ("Vertical 9:16 — Shorts / Reels / TikTok (1080×1920)", 1080, 1920),
    ("Cuadrado 1:1 (1080×1080)", 1080, 1080),
    ("Personalizado", 0, 0),
]
COMMON_FPS = ["23.976", "24", "25", "29.97", "30", "50", "59.94", "60"]


def parse_fps(text: str) -> float:
    """'29,97' -> 29.97. Lanza ValueError si no es un número razonable."""
    value = float(str(text).strip().replace(",", "."))
    if not 1.0 <= value <= 240.0:
        raise ValueError("fps fuera de rango")
    return value


class SequenceDialog(QDialog):
    """Nuevo proyecto / configuración de la secuencia."""

    def __init__(self, parent=None, width: int = 1920, height: int = 1080, fps: float = 30.0,
                 title: str = "Configuración de la secuencia", adapt_option: bool = False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)

        form = QFormLayout(self)

        self.preset = QComboBox()
        for label, w, h in SEQUENCE_PRESETS:
            self.preset.addItem(label, (w, h))
        form.addRow("Formato:", self.preset)

        self.spin_w = QSpinBox()
        self.spin_w.setRange(16, 8192)
        self.spin_w.setSingleStep(2)
        self.spin_w.setSuffix(" px")
        self.spin_h = QSpinBox()
        self.spin_h.setRange(16, 8192)
        self.spin_h.setSingleStep(2)
        self.spin_h.setSuffix(" px")
        size_row = QHBoxLayout()
        size_row.addWidget(self.spin_w)
        size_row.addWidget(QLabel("×"))
        size_row.addWidget(self.spin_h)
        form.addRow("Resolución:", size_row)

        self.fps = QComboBox()
        self.fps.setEditable(True)
        self.fps.addItems(COMMON_FPS)
        self.fps.setCurrentText(f"{fps:g}")
        form.addRow("Fotogramas por segundo:", self.fps)

        self.adapt = QCheckBox("Ajustar la secuencia al primer clip que agregue")
        self.adapt.setChecked(True)
        self.adapt.setVisible(adapt_option)
        if adapt_option:
            form.addRow("", self.adapt)

        self.error = QLabel("")
        self.error.setStyleSheet("color: #f87171;")
        form.addRow("", self.error)

        buttons = QHBoxLayout()
        buttons.addStretch()
        ok = QPushButton("Aceptar")
        ok.setObjectName("PlayButton")
        ok.clicked.connect(self._accept)
        cancel = QPushButton("Cancelar")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(ok)
        buttons.addWidget(cancel)
        form.addRow(buttons)

        self.spin_w.setValue(width)
        self.spin_h.setValue(height)
        self._select_matching_preset(width, height)
        self.preset.currentIndexChanged.connect(self._on_preset)

    def _select_matching_preset(self, width: int, height: int) -> None:
        idx = next((i for i, (_, w, h) in enumerate(SEQUENCE_PRESETS) if (w, h) == (width, height)),
                   len(SEQUENCE_PRESETS) - 1)
        self.preset.setCurrentIndex(idx)

    def _on_preset(self, _index: int) -> None:
        w, h = self.preset.currentData() or (0, 0)
        if w and h:
            self.spin_w.setValue(w)
            self.spin_h.setValue(h)

    def _accept(self) -> None:
        try:
            parse_fps(self.fps.currentText())
        except ValueError:
            self.error.setText("Los fps deben ser un número entre 1 y 240 (por ejemplo 30 o 29.97).")
            return
        self.accept()

    def values(self) -> Tuple[int, int, float]:
        w = self.spin_w.value() // 2 * 2
        h = self.spin_h.value() // 2 * 2
        return w, h, parse_fps(self.fps.currentText())

    def adapt_to_first_clip(self) -> bool:
        return self.adapt.isVisible() and self.adapt.isChecked()


# --------------------------------------------------------------------------
# Exportar
# --------------------------------------------------------------------------

class ExportWorker(QThread):
    """Renderiza en un hilo. Trabaja sobre una COPIA del proyecto: editar mientras exporta no la afecta."""

    progress = Signal(int)
    status = Signal(str)
    stats = Signal(dict)
    done = Signal(str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, project, output: str, options: dict, in_out, parent=None):
        super().__init__(parent)
        self._project = project
        self._output = output
        self._options = options
        self._in_out = in_out
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            path = render_project(self._project, self._output,
                                  on_progress=lambda f: self.progress.emit(int(f * 100)),
                                  should_cancel=lambda: self._cancel,
                                  in_out=self._in_out,
                                  on_status=self.status.emit, on_stats=self.stats.emit, **self._options)
        except RenderCancelled:
            self.cancelled.emit()
        except EditorError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:                                  # noqa: BLE001 - nunca dejar morir el hilo en silencio
            logging.exception("Error inesperado al exportar")
            self.failed.emit(f"Error inesperado: {exc}")
        else:
            self.done.emit(path)


class PreviewWorker(QThread):
    """Mejora UN fotograma en un hilo (la interfaz no se congela)."""

    done = Signal(object, object)
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, project, t: float, settings: EnhanceSettings, parent=None):
        super().__init__(parent)
        self._project, self._t, self._settings = project, t, settings

    def run(self) -> None:
        try:
            from pyedit.enhance.preview import preview_frame
            orig, enh = preview_frame(self._project, self._t, self._settings, on_status=self.status.emit)
        except EditorError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:                                  # noqa: BLE001
            logging.exception("Error en la vista previa de la mejora")
            self.failed.emit(f"Error inesperado: {exc}")
        else:
            self.done.emit(orig, enh)


def _bgr_pixmap(frame, max_w: int) -> QPixmap:
    h, w = frame.shape[:2]
    image = QImage(frame.tobytes(), w, h, 3 * w, QImage.Format.Format_BGR888).copy()
    pix = QPixmap.fromImage(image)
    return pix.scaledToWidth(max_w, Qt.TransformationMode.SmoothTransformation) if w > max_w else pix


class FramePreviewDialog(QDialog):
    """Original y mejorado lado a lado, para decidir los ajustes antes de exportar todo."""

    def __init__(self, original, enhanced, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Vista previa de un fotograma — {APP_TITLE}")
        root = QVBoxLayout(self)
        row = QHBoxLayout()
        for title, frame in (("Original", original), ("Mejorado", enhanced)):
            col = QVBoxLayout()
            head = QLabel(f"{title} ({frame.shape[1]}×{frame.shape[0]})")
            head.setObjectName("Hint")
            pic = QLabel()
            pic.setPixmap(_bgr_pixmap(frame, 560))
            col.addWidget(head)
            col.addWidget(pic)
            row.addLayout(col)
        root.addLayout(row)
        close = QPushButton("Cerrar")
        close.clicked.connect(self.accept)
        root.addWidget(close)


class ExportDialog(QDialog):
    """Exportar: pestaña «General» (la de siempre) y pestaña «Mejora de video» (reescalado y limpieza, opcional)."""

    def __init__(self, controller: Controller, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Exportar — {APP_TITLE}")
        self.setMinimumWidth(640)
        self.c = controller
        self.settings = settings
        self.worker: Optional[ExportWorker] = None
        self.result_path = ""
        self._loading = False
        self._env_done = False
        project = controller.project
        self.store = el.ExportPresetStore(os.path.join(os.path.dirname(os.path.abspath(settings.path)),
                                                        "export_presets.json"))

        folder = settings.get("export_dir") or (
            os.path.dirname(controller.path) if controller.path
            else os.path.join(os.path.expanduser("~"), "Videos"))
        name = os.path.splitext(os.path.basename(controller.path))[0] if controller.path else project.name

        # ---- pestaña General (formulario original) ---------------------------------------------
        form = QFormLayout()
        last_container = str(settings.get("export_container") or DEFAULT_CONTAINER)
        self.container = QComboBox()
        self.container.addItems(list(CONTAINERS))
        self.container.setCurrentText(last_container if last_container in CONTAINERS else DEFAULT_CONTAINER)
        self.path_edit = QLineEdit(suggest_output(name, folder, container_ext(self.container.currentText())))
        browse = QPushButton("Examinar…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.path_edit, 1)
        row.addWidget(browse)
        form.addRow("Guardar como:", row)
        self.container.currentIndexChanged.connect(self._container_changed)
        form.addRow("Formato:", self.container)
        self.embed = QCheckBox("Incrustar el proyecto dentro del .cat (para poder recuperarlo y seguir editando)")
        self.embed.setChecked(bool(settings.get("export_embed_project", True)))
        form.addRow("", self.embed)

        self.hw_mode = str(settings.get("encoder_mode", "auto"))
        self.hw_profile = hardware.get_profile(wait=3.0)          # None si aún no terminó: se usa la CPU
        names = available_presets(self.hw_profile, self.hw_mode)
        self.preset = QComboBox()
        self.preset.addItems(names)
        last = settings.get("export_preset") or DEFAULT_PRESET
        self.preset.setCurrentText(last if last in names else DEFAULT_PRESET)
        self.preset.currentIndexChanged.connect(self._update_summary)
        form.addRow("Calidad:", self.preset)

        # rango de exportación: toda la secuencia / marcas I-O / personalizado con inicio y fin exactos
        self._marked = controller.export_range()
        self.range = QComboBox()
        self.range.addItem(el.RANGE_LABELS[el.RANGE_ALL], el.RANGE_ALL)
        if self._marked:
            self.range.addItem(f"{el.RANGE_LABELS[el.RANGE_INOUT]} ({fmt_clock(self._marked[0])} – "
                               f"{fmt_clock(self._marked[1])})", el.RANGE_INOUT)
            self.range.setCurrentIndex(1)
        self.range.addItem(el.RANGE_LABELS[el.RANGE_CUSTOM], el.RANGE_CUSTOM)
        self.range.currentIndexChanged.connect(self._range_changed)
        start0, end0 = self._marked or (0.0, project.duration)
        self.r_start = QLineEdit(el.format_clock(start0))
        self.r_end = QLineEdit(el.format_clock(end0))
        self.r_start.setToolTip("Inicio (h:mm:ss.mmm, m:ss o segundos)")
        self.r_end.setToolTip("Fin (h:mm:ss.mmm, m:ss o segundos)")
        for edit in (self.r_start, self.r_end):
            edit.setMaximumWidth(120)
            edit.editingFinished.connect(self._fields_edited)
        self.custom_row = QWidget()
        crow = QHBoxLayout(self.custom_row)
        crow.setContentsMargins(0, 0, 0, 0)
        crow.addWidget(QLabel("Inicio:"))
        crow.addWidget(self.r_start)
        crow.addWidget(QLabel("Fin:"))
        crow.addWidget(self.r_end)
        crow.addStretch()
        # minilínea del rango (la misma línea de tiempo del monitor de origen, ahora mostrando la secuencia)
        cache = getattr(parent, "cache", None) or MediaCache(
            os.path.join(os.path.dirname(os.path.abspath(settings.path)), "cache"))
        self.range_strip = MediaStrip(cache, str(settings.get("theme")))
        self.range_strip.set_sequence(project)
        self.range_strip.set_position(controller.playhead, follow=False)
        self.range_strip.seek_requested.connect(lambda t: self.range_strip.set_position(t, follow=False))
        self.range_strip.marks_changed.connect(self._strip_marks_changed)
        # ---- el formulario se reparte en TRES columnas ------------------------------------------------------
        # izquierda: destinos + cola · centro: ajustes en secciones plegables · derecha: vista previa y rango
        range_box = QWidget()
        rb = QVBoxLayout(range_box)
        rb.setContentsMargins(0, 0, 0, 0)
        rform = QFormLayout()
        rform.addRow("Qué exportar:", self.range)
        rform.addRow("", self.custom_row)
        rb.addLayout(rform)
        rb.addWidget(self.range_strip)

        file_box = QWidget()
        file_box.setLayout(form)

        enhance_tab = self._build_enhance_tab()
        self.sec_file = CollapsibleSection("Archivo de medios", file_box, True)
        self.sec_enh = CollapsibleSection("Mejora de video (reescalado y limpieza)", enhance_tab, False)
        self.sec_enh.toggled.connect(self._enh_section_toggled)

        # presets de exportación (arriba del centro)
        self.saved = QComboBox()
        self.saved.setMinimumWidth(200)
        self.btn_save_preset = QPushButton("Guardar preset…")
        self.btn_save_preset.clicked.connect(self._save_preset)
        self.btn_del_preset = QPushButton("Borrar")
        self.btn_del_preset.clicked.connect(self._delete_preset)
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Preset:"))
        prow.addWidget(self.saved, 1)
        prow.addWidget(self.btn_save_preset)
        prow.addWidget(self.btn_del_preset)
        self._fill_presets()
        self.saved.activated.connect(self._preset_chosen)

        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(8, 8, 8, 8)
        cl.addLayout(prow)
        cl.addWidget(self.sec_file)
        cl.addWidget(self.sec_enh)
        cl.addStretch(1)
        self.center = QScrollArea()
        self.center.setWidgetResizable(True)
        self.center.setFrameShape(QFrame.Shape.NoFrame)
        self.center.setWidget(center)

        self.summary = QLabel("")
        self.summary.setObjectName("Hint")
        self.summary.setWordWrap(True)
        preview = QWidget()
        pl = QVBoxLayout(preview)
        pl.setContentsMargins(8, 8, 8, 8)
        head = QLabel("Vista previa y rango")
        head.setStyleSheet("font-weight: 600;")
        pl.addWidget(head)
        pl.addWidget(range_box)
        pl.addWidget(self.summary)
        pl.addStretch(1)

        # columna izquierda: Destinos y Cola de exportación
        self.queue = ExportQueue()
        self.qworker: Optional[ExportWorker] = None
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(8, 8, 8, 8)
        h1 = QLabel("Destinos")
        h1.setStyleSheet("font-weight: 600;")
        dest = QLabel("▣  Archivo de medios")
        dest.setObjectName("Hint")
        h2 = QLabel("Cola de exportación")
        h2.setStyleSheet("font-weight: 600;")
        self.queue_list = QListWidget()
        self.queue_list.setMinimumHeight(160)
        self.queue_list.currentRowChanged.connect(self._queue_selection)
        qrow = QHBoxLayout()
        self.q_up = self._small("▲", "Subir en la cola", lambda: self._queue_move(-1))
        self.q_down = self._small("▼", "Bajar en la cola", lambda: self._queue_move(1))
        self.q_cancel = self._small("⏹", "Cancelar este trabajo", self._queue_cancel)
        self.q_retry = self._small("↻", "Reintentar este trabajo", self._queue_retry)
        self.q_remove = self._small("✕", "Quitar de la cola", self._queue_remove)
        for b in (self.q_up, self.q_down, self.q_cancel, self.q_retry, self.q_remove):
            qrow.addWidget(b)
        qrow.addStretch(1)
        self.q_start = QPushButton("Iniciar la cola")
        self.q_start.clicked.connect(self._queue_start)
        self.q_stop = QPushButton("Detener")
        self.q_stop.clicked.connect(self._queue_stop)
        self.q_clear = QPushButton("Quitar los terminados")
        self.q_clear.clicked.connect(self._queue_clear)
        for w in (h1, dest, h2, self.queue_list):
            ll.addWidget(w)
        ll.addLayout(qrow)
        ll.addWidget(self.q_start)
        ll.addWidget(self.q_stop)
        ll.addWidget(self.q_clear)
        left.setMinimumWidth(230)
        left.setMaximumWidth(300)

        columns = QSplitter(Qt.Orientation.Horizontal)
        columns.addWidget(left)
        columns.addWidget(self.center)
        columns.addWidget(preview)
        columns.setStretchFactor(0, 0)
        columns.setStretchFactor(1, 3)
        columns.setStretchFactor(2, 2)
        columns.setSizes([250, 560, 380])

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.status = QLabel("")
        self.status.setWordWrap(True)

        self.btn_add_queue = QPushButton("Agregar a la cola")
        self.btn_add_queue.setToolTip("Guarda estos ajustes como un trabajo de la cola y te deja seguir editando o preparar otro.")
        self.btn_add_queue.clicked.connect(self._add_to_queue)
        self.btn_export = QPushButton("Exportar")
        self.btn_export.setObjectName("PlayButton")
        self.btn_export.clicked.connect(self._start)
        self.btn_cancel = QPushButton("Cerrar")
        self.btn_cancel.clicked.connect(self._cancel_clicked)
        self.btn_folder = QPushButton("Abrir carpeta")
        self.btn_folder.clicked.connect(self._open_folder)
        self.btn_folder.hide()

        buttons = QHBoxLayout()
        buttons.addWidget(self.btn_folder)
        buttons.addStretch()
        buttons.addWidget(self.btn_add_queue)
        buttons.addWidget(self.btn_export)
        buttons.addWidget(self.btn_cancel)

        self.setMinimumWidth(1000)
        self.resize(1180, 720)
        root = QVBoxLayout(self)
        root.addWidget(columns, 1)
        root.addWidget(self.progress)
        root.addWidget(self.status)
        root.addLayout(buttons)

        self._form_widgets = (self.path_edit, browse, self.container, self.embed, self.preset, self.range,
                              self.r_start, self.r_end, self.range_strip, self.center, self.saved,
                              self.btn_save_preset, self.btn_del_preset, self.btn_preview, self.btn_diag,
                              self.btn_add_queue)
        self._load_enhance(el.initial_enhance(settings))
        self._range_changed()
        self._container_changed()
        self._refresh_queue()

    # ---- pestaña Mejora ------------------------------------------------------------------------------

    @staticmethod
    def _slider(lo: int, hi: int, suffix: str):
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(lo, hi)
        label = QLabel(f"0{suffix}")
        label.setMinimumWidth(48)
        slider.valueChanged.connect(lambda v, lb=label, sf=suffix: lb.setText(f"{v}{sf}"))
        row = QHBoxLayout()
        row.addWidget(slider, 1)
        row.addWidget(label)
        return slider, row

    def _combo(self, items) -> QComboBox:
        box = QComboBox()
        for item in items:
            box.addItem(item)
        return box

    def _build_enhance_tab(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        self.enh_on = QCheckBox("Activar la mejora de video (reescalado y limpieza)")
        self.enh_on.setToolTip("Opcional. Sin activarla, la exportación es de una sola pasada como siempre.")
        self.enh_on.toggled.connect(self._enhance_toggled)
        outer.addWidget(self.enh_on)

        self.enh_body = QWidget()
        form = QFormLayout(self.enh_body)
        self.e_engine = QComboBox()
        for key, label in ENGINES.items():
            self.e_engine.addItem(label, key)
        self.e_engine.currentIndexChanged.connect(self._engine_changed)
        form.addRow("Motor:", self.e_engine)
        self.e_target = self._combo(TARGETS)
        form.addRow("Resolución final:", self.e_target)
        self.e_profile = self._combo(PROFILES)
        self.e_profile.currentIndexChanged.connect(self._profile_changed)
        form.addRow("Perfil de IA:", self.e_profile)
        self.profile_help = QLabel("")
        self.profile_help.setObjectName("Hint")
        self.profile_help.setWordWrap(True)
        form.addRow("", self.profile_help)
        self.e_preset = self._combo(PRESET_NAMES)
        self.e_preset.activated.connect(self._enhance_preset_chosen)
        form.addRow("Ajustes de calidad:", self.e_preset)
        self.e_denoise = self._combo(DENOISE_CHOICES)
        form.addRow("Limpiar compresión antes:", self.e_denoise)
        self.e_intensity, row = self._slider(60, 100, " %")
        form.addRow("Intensidad de la IA:", row)
        self.e_sharp, row = self._slider(0, 100, "")
        form.addRow("Nitidez:", row)
        self.e_stab = self._combo(STAB_CHOICES)
        form.addRow("Estabilizar parpadeo:", self.e_stab)
        self.e_grain, row = self._slider(0, 100, "")
        form.addRow("Textura (grano):", row)
        self.e_power = self._combo(POWER_MODES)
        form.addRow("Modo de potencia:", self.e_power)
        self.e_temp = QSpinBox()
        self.e_temp.setRange(70, 90)
        self.e_temp.setSuffix(" °C")
        form.addRow("Pausar la GPU a:", self.e_temp)
        self.e_test = QCheckBox(f"Modo prueba: solo los primeros {TEST_SECONDS:.0f} segundos")
        form.addRow("", self.e_test)
        self.e_awake = QCheckBox("Evitar que el equipo se suspenda mientras exporta")
        form.addRow("", self.e_awake)
        self.e_beep = QCheckBox("Avisar con un sonido al terminar")
        form.addRow("", self.e_beep)
        outer.addWidget(self.enh_body)

        self.plan_label = QLabel("")
        self.plan_label.setWordWrap(True)
        self.env_label = QLabel("")
        self.env_label.setObjectName("Hint")
        self.env_label.setWordWrap(True)
        outer.addWidget(self.plan_label)
        outer.addWidget(self.env_label)
        tools = QHBoxLayout()
        self.btn_preview = QPushButton("Vista previa de un fotograma")
        self.btn_preview.setToolTip("Mejora solo el fotograma donde está el cabezal y lo compara con el original.")
        self.btn_preview.clicked.connect(self._preview_frame)
        self.btn_diag = QPushButton("Copiar diagnóstico")
        self.btn_diag.setToolTip("Copia un informe de lo que hay instalado (GPU, PyTorch, modelos…).")
        self.btn_diag.clicked.connect(self._copy_diagnostics)
        tools.addWidget(self.btn_preview)
        tools.addWidget(self.btn_diag)
        tools.addStretch()
        outer.addLayout(tools)
        outer.addStretch()

        for box in (self.e_target, self.e_denoise, self.e_stab, self.e_power):
            box.currentIndexChanged.connect(self._manual_edit)
        for slider in (self.e_intensity, self.e_sharp, self.e_grain):
            slider.valueChanged.connect(self._manual_edit)
        for box in (self.e_target, self.e_engine, self.e_test, self.e_denoise, self.e_stab):
            (box.toggled if isinstance(box, QCheckBox) else box.currentIndexChanged).connect(self._update_summary)
        return page

    def _gather_enhance(self) -> EnhanceSettings:
        return EnhanceSettings(
            enabled=self.enh_on.isChecked(), engine=self.e_engine.currentData() or "ai",
            target=self.e_target.currentText(), profile=self.e_profile.currentText(),
            preset=self.e_preset.currentText(), denoise=self.e_denoise.currentText(),
            intensity=self.e_intensity.value(), sharp=self.e_sharp.value(),
            stabilize=self.e_stab.currentText(), grain=self.e_grain.value(), power=self.e_power.currentText(),
            temp_limit=self.e_temp.value(), test_mode=self.e_test.isChecked(), keep_awake=self.e_awake.isChecked(),
            beep=self.e_beep.isChecked()).normalized()

    def _load_enhance(self, es: EnhanceSettings) -> None:
        self._loading = True
        try:
            self.enh_on.setChecked(es.enabled)
            self.e_engine.setCurrentIndex(max(0, self.e_engine.findData(es.engine)))
            for box, value in ((self.e_target, es.target), (self.e_profile, es.profile), (self.e_preset, es.preset),
                               (self.e_denoise, es.denoise), (self.e_stab, es.stabilize), (self.e_power, es.power)):
                box.setCurrentText(value)
            self.e_intensity.setValue(es.intensity)
            self.e_sharp.setValue(es.sharp)
            self.e_grain.setValue(es.grain)
            self.e_temp.setValue(es.temp_limit)
            self.e_test.setChecked(es.test_mode)
            self.e_awake.setChecked(es.keep_awake)
            self.e_beep.setChecked(es.beep)
        finally:
            self._loading = False
        self._enhance_toggled()
        self._engine_changed()
        self._profile_changed()

    def _enhance_toggled(self, *_args) -> None:
        on = self.enh_on.isChecked()
        self.enh_body.setEnabled(on)
        self._env_done = False
        if on and self.sec_enh.is_open():
            self._refresh_env()
        self._update_summary()

    def _engine_changed(self, *_args) -> None:
        ai = (self.e_engine.currentData() or "ai") == "ai"
        for w in (self.e_profile, self.e_temp):
            w.setEnabled(ai)
        self.profile_help.setVisible(ai)
        self._env_done = False
        if self.enh_on.isChecked() and self.sec_enh.is_open() and not self._loading:
            self._refresh_env()
        self._update_summary()

    def _profile_changed(self, *_args) -> None:
        self.profile_help.setText(PROFILE_HELP.get(self.e_profile.currentText(), ""))

    def _enhance_preset_chosen(self, *_args) -> None:
        """Fiel / Balance / Detalle llenan los controles; «Manual» no toca nada."""
        es = self._gather_enhance().apply_preset(self.e_preset.currentText())
        self._loading = True
        try:
            for box, value in ((self.e_denoise, es.denoise), (self.e_stab, es.stabilize)):
                box.setCurrentText(value)
            self.e_intensity.setValue(es.intensity)
            self.e_sharp.setValue(es.sharp)
            self.e_grain.setValue(es.grain)
        finally:
            self._loading = False
        self._update_summary()

    def _manual_edit(self, *_args) -> None:
        if not self._loading and self.e_preset.currentText() != "Manual":
            self.e_preset.setCurrentText("Manual")

    def _enh_section_toggled(self, opened: bool) -> None:
        if opened and self.enh_on.isChecked() and not self._env_done:
            self._refresh_env()

    def _preview_frame(self) -> None:
        es = self._gather_enhance()
        es.enabled = True
        self.btn_preview.setEnabled(False)
        self.status.setText("Preparando la vista previa…")
        self._preview = PreviewWorker(self.c.project.clone(), self.c.playhead, es, self)
        self._preview.status.connect(self.status.setText)
        self._preview.failed.connect(self._preview_failed)
        self._preview.done.connect(self._preview_done)
        self._preview.start()

    def _preview_done(self, original, enhanced) -> None:
        self.btn_preview.setEnabled(True)
        self.status.setText("")
        FramePreviewDialog(original, enhanced, self).exec()

    def _preview_failed(self, message: str) -> None:
        self.btn_preview.setEnabled(True)
        self.status.setText("✖ No se pudo hacer la vista previa.")
        QMessageBox.warning(self, APP_TITLE, message)

    def _copy_diagnostics(self) -> None:
        from pyedit.enhance import diagnostics
        es = self._gather_enhance()
        text = diagnostics.build_report(es, include_ai=es.engine == "ai")
        QGuiApplication.clipboard().setText(text)
        self.env_label.setText(text + "\n\n(Copiado al portapapeles.)")

    def _refresh_env(self) -> None:
        self.env_label.setText("Comprobando lo que hay instalado…")
        self.env_label.repaint()
        self.env_label.setText(el.environment_text(self._gather_enhance()))
        self._env_done = True

    # ---- presets de exportación -------------------------------------------------------------------------

    def _fill_presets(self, select: str = "") -> None:
        self.saved.blockSignals(True)
        self.saved.clear()
        self.saved.addItem("— elegir preset —")
        for n in self.store.names():
            self.saved.addItem(n + ("" if self.store.is_builtin(n) else "  (mío)"), n)
        idx = self.saved.findData(select) if select else 0
        self.saved.setCurrentIndex(max(0, idx))
        self.saved.blockSignals(False)

    def _preset_chosen(self, *_args) -> None:
        name = self.saved.currentData()
        data = self.store.get(name) if name else None
        if not data:
            return
        es = EnhanceSettings.from_dict(data["enhance"])
        if self.store.is_builtin(name):                           # los de fábrica no pisan potencia/temperatura/avisos
            current = self._gather_enhance()
            for key in el.GLOBAL_KEYS:
                setattr(es, key, getattr(current, key))
        self._load_enhance(es)
        if data["quality"] in [self.preset.itemText(i) for i in range(self.preset.count())]:
            self.preset.setCurrentText(data["quality"])
        container = data.get("container")
        if container in CONTAINERS:
            self.container.setCurrentText(container)
        self._env_done = False
        self._update_summary()

    def _save_preset(self) -> None:
        name, ok = QInputDialog.getText(self, "Guardar preset", "Nombre del preset:")
        if not ok:
            return
        try:
            final = self.store.save(name, self.preset.currentText(), self._gather_enhance(),
                                    self.container.currentText())
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, APP_TITLE, str(exc))
            return
        self._fill_presets(final)
        self.status.setText(f"Preset «{final}» guardado.")

    def _delete_preset(self) -> None:
        name = self.saved.currentData()
        if not name:
            return
        if self.store.is_builtin(name):
            QMessageBox.information(self, APP_TITLE, "Los presets de fábrica no se pueden borrar.")
            return
        answer = QMessageBox.question(self, APP_TITLE, f"¿Borrar el preset «{name}»?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes and self.store.delete(name):
            self._fill_presets()
            self.status.setText(f"Preset «{name}» borrado.")

    # ---- resumen -----------------------------------------------------------------------------------------

    def _ext(self) -> str:
        return container_ext(self.container.currentText())

    def _container_changed(self, *_args) -> None:
        ext = self._ext()
        self.embed.setVisible(ext == ".cat")
        text = self.path_edit.text().strip()
        if text:
            self.path_edit.setText(with_extension(text, ext))
        self._update_summary()

    def _range_changed(self, *_args) -> None:
        mode = self.range.currentData()
        self.custom_row.setVisible(mode == el.RANGE_CUSTOM)
        self._sync_strip()
        self._update_summary()

    def _fields_edited(self) -> None:
        self._sync_strip()
        self._update_summary()

    def _sync_strip(self) -> None:
        """La minilínea muestra el rango que describen el selector y los campos de inicio/fin."""
        mode = self.range.currentData()
        if mode == el.RANGE_ALL:
            self.range_strip.set_marks(None, None)
            return
        try:
            rng = self._selected_range()
        except ValueError:
            return                                           # lo escrito aún no es válido: se deja como estaba
        self.range_strip.set_marks(*(rng or (None, None)))

    def _strip_marks_changed(self, a, b) -> None:
        """Arrastrar las banderas de la minilínea = rango personalizado con inicio y fin exactos."""
        m = self.range_strip.view.marks()
        if m is None:
            return
        self.r_start.setText(el.format_clock(m[0]))
        self.r_end.setText(el.format_clock(m[1]))
        idx = self.range.findData(el.RANGE_CUSTOM)
        if self.range.currentIndex() != idx:
            self.range.blockSignals(True)
            self.range.setCurrentIndex(idx)
            self.range.blockSignals(False)
            self.custom_row.setVisible(True)
        self._update_summary()

    def _selected_range(self):
        """(inicio, fin) o None = toda la secuencia. ValueError con mensaje legible si lo escrito no vale."""
        return el.resolve_range(self.range.currentData(), self.c.project.duration, self._marked,
                                (self.r_start.text(), self.r_end.text()))

    def _update_summary(self, *_args) -> None:
        project = self.c.project
        opts = preset_options(self.preset.currentText())
        es = self._gather_enhance()
        try:
            rng = self._selected_range()
            range_error = ""
        except ValueError as exc:
            rng, range_error = None, str(exc)
        if es.enabled:
            from pyedit.enhance.export import effective_range
            a, b = effective_range(project, rng, es.test_mode)
            seconds = b - a
            plan = plan_for(project.width // 2 * 2, project.height // 2 * 2, es)
            w, h = plan.out_w, plan.out_h
            self.plan_label.setText(("" if plan.ok else "⚠ ") + plan.message +
                                    (f" Mejora {'con IA' if es.engine == 'ai' else 'clásica'}"
                                     f"{' · modo prueba' if es.test_mode else ''}."))
            extra = f" · mejora a {es.target}"
        else:
            w, h = output_size(project, opts.get("scale", 1.0))
            seconds = (rng[1] - rng[0]) if rng else project.duration
            self.plan_label.setText("")
            extra = ""
        text = (f"{w}×{h} · {project.fps:g} fps · {fmt_clock(seconds)} · "
                f"{encoder_label(self.preset.currentText(), self.hw_profile, self.hw_mode)} + AAC ({self._ext()}){extra}")
        self.summary.setText(("⚠ " + range_error) if range_error else text)

    # ---- acciones ----------------------------------------------------------------------------------------

    def _browse(self) -> None:
        ext = self._ext()
        label = "Video MP4 (*.mp4)" if ext == ".mp4" else "Video CAT (*.cat)"
        path, _ = QFileDialog.getSaveFileName(self, "Exportar como", self.path_edit.text(), label)
        if path:
            self.path_edit.setText(path if path.lower().endswith(ext) else with_extension(path, ext))

    def _set_busy(self, busy: bool, queue: bool = False) -> None:
        for w in self._form_widgets:
            w.setEnabled(not busy or (queue and w is self.btn_add_queue))
        self.btn_export.setEnabled(not busy)
        self.btn_cancel.setText("Cancelar exportación" if busy else "Cerrar")
        self.btn_cancel.setEnabled(True)
        if busy:
            self.btn_folder.hide()

    def _collect(self, for_queue: bool = False):
        """Valida el formulario y devuelve (salida, rango, mejora, opciones de render) o None si algo falla."""
        out = self.path_edit.text().strip()
        if not out:
            QMessageBox.warning(self, APP_TITLE, "Escribe dónde guardar el video.")
            return None
        try:
            rng = self._selected_range()
        except ValueError as exc:
            QMessageBox.warning(self, APP_TITLE, str(exc))
            return None
        es = self._gather_enhance()
        if es.enabled:
            plan = plan_for(self.c.project.width // 2 * 2, self.c.project.height // 2 * 2, es)
            if not plan.ok:
                self.sec_enh.set_open(True)
                QMessageBox.warning(self, APP_TITLE, plan.message)
                return None
        if not out.lower().endswith(self._ext()):
            out = with_extension(out, self._ext())
            self.path_edit.setText(out)
        if for_queue:
            taken = {os.path.abspath(i.output) for i in self.queue.items}
            if os.path.abspath(out) in taken or os.path.exists(out):
                out = unique_path(out)                        # en la cola nunca se pisan dos trabajos
                while os.path.abspath(out) in taken:
                    out = unique_path(with_extension(os.path.splitext(out)[0] + " (cola)", self._ext()))
        elif os.path.exists(out):
            answer = QMessageBox.question(self, APP_TITLE, f"«{os.path.basename(out)}» ya existe. ¿Reemplazarlo?",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return None
        self.settings.set("export_preset", self.preset.currentText())
        self.settings.set("export_container", self.container.currentText())
        self.settings.set("export_embed_project", self.embed.isChecked())
        self.settings.set("export_dir", os.path.dirname(os.path.abspath(out)))
        el.store_last_look(self.settings, es)
        options = render_options(self.preset.currentText(), self.hw_profile, self.hw_mode)
        if self._ext() == ".cat" and self.embed.isChecked():
            options["embed_project"] = True
        if es.enabled:
            options["enhance"] = es
        return out, rng, es, options

    def _start(self) -> None:
        job = self._collect()
        if job is None:
            return
        out, rng, _es, options = job
        self.progress.setValue(0)
        self.status.setText("Exportando…")
        self._set_busy(True)
        self.worker = ExportWorker(self.c.project.clone(), out, options, rng, self)
        self._job_id = self._jobs_start(os.path.basename(out), self.worker.cancel)
        self.worker.progress.connect(lambda v: (self.progress.setValue(v), self._jobs_update(self._job_id, v)))
        self.worker.status.connect(self.status.setText)
        self.worker.stats.connect(self._on_stats)
        self.worker.done.connect(self._on_done)
        self.worker.failed.connect(self._on_failed)
        self.worker.cancelled.connect(self._on_cancelled)
        self.worker.start()

    # ---- cola de exportación ----------------------------------------------------------------------------

    @staticmethod
    def _small(text: str, tip: str, slot) -> QPushButton:
        b = QPushButton(text)
        b.setToolTip(tip)
        b.setFixedWidth(34)
        b.clicked.connect(slot)
        return b

    def _selected_job(self):
        row = self.queue_list.currentRow()
        return self.queue.items[row] if 0 <= row < len(self.queue.items) else None

    def _refresh_queue(self) -> None:
        keep = self.queue_list.currentRow()
        self.queue_list.clear()
        for item in self.queue.items:
            self.queue_list.addItem(item.label())
        if self.queue.items:
            self.queue_list.setCurrentRow(max(0, min(keep, len(self.queue.items) - 1)))
        self._queue_selection()

    def _queue_selection(self, *_args) -> None:
        job = self._selected_job()
        busy_job = job is not None and job.status == ENCODING
        self.q_up.setEnabled(job is not None and not busy_job and self.queue_list.currentRow() > 0)
        self.q_down.setEnabled(job is not None and not busy_job and self.queue_list.currentRow() < len(self.queue.items) - 1)
        self.q_remove.setEnabled(job is not None and not busy_job)
        self.q_cancel.setEnabled(job is not None and job.status in ("ready", ENCODING))
        self.q_retry.setEnabled(job is not None and job.status in (FAILED, CANCELLED))
        self.q_start.setEnabled(not self.queue.running and self.queue.has_ready()
                                and (self.worker is None or not self.worker.isRunning()))
        self.q_stop.setEnabled(self.queue.running)
        self.q_clear.setEnabled(self.queue.has_finished())

    def _add_to_queue(self) -> None:
        job = self._collect(for_queue=True)
        if job is None:
            return
        out, rng, _es, options = job
        self.queue.add(os.path.basename(out), out, self.c.project.clone(), options, rng, self.summary.text())
        self.path_edit.setText(unique_path(out) if not self.queue.running else out)
        self._refresh_queue()
        self.status.setText(f"«{os.path.basename(out)}» está en la cola. Cambia los ajustes y agrega otro, o inicia la cola.")

    def _queue_move(self, by: int) -> None:
        job = self._selected_job()
        if job is not None and self.queue.move(job.id, by):
            self.queue_list.setCurrentRow(self.queue.index(job.id))
            self._refresh_queue()
            self.queue_list.setCurrentRow(self.queue.index(job.id))

    def _queue_remove(self) -> None:
        job = self._selected_job()
        if job is not None and self.queue.remove(job.id):
            self._refresh_queue()

    def _queue_cancel(self) -> None:
        job = self._selected_job()
        if job is None:
            return
        kind = self.queue.cancel(job.id)
        if kind == "worker" and self.qworker is not None:
            self.qworker.cancel()
        self._refresh_queue()

    def _queue_retry(self) -> None:
        job = self._selected_job()
        if job is not None and self.queue.retry(job.id):
            self._refresh_queue()

    def _queue_clear(self) -> None:
        self.queue.clear_finished()
        self._refresh_queue()

    def _queue_start(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        item = self.queue.start()
        self._set_busy(True, queue=True)
        self._run_queue_item(item)

    def _queue_stop(self) -> None:
        """Detener: el trabajo que está exportando se cancela y no se lanza ninguno más."""
        self.queue.stop()
        if self.qworker is not None and self.qworker.isRunning():
            self.qworker.cancel()
        self._refresh_queue()

    def _run_queue_item(self, item) -> None:
        self._refresh_queue()
        if item is None:
            self.qworker = None
            self._set_busy(False)
            self.progress.setValue(0)
            done = sum(1 for i in self.queue.items if i.status == DONE)
            self.status.setText(f"Cola terminada: {done} de {len(self.queue.items)} trabajos listos.")
            return
        self.progress.setValue(0)
        self.status.setText(f"Cola · exportando «{item.name}»…")
        worker = ExportWorker(item.project, item.output, item.options, item.in_out, self)
        self.qworker = worker
        jid = item.id
        self._qjob = self._jobs_start(item.name, worker.cancel)
        worker.progress.connect(lambda p, j=jid: self._queue_progress(j, p))
        worker.status.connect(self.status.setText)
        worker.stats.connect(self._on_stats)
        worker.done.connect(lambda path, j=jid: self._queue_finished(j, DONE, path))
        worker.failed.connect(lambda msg, j=jid: self._queue_finished(j, FAILED, msg))
        worker.cancelled.connect(lambda j=jid: self._queue_finished(j, CANCELLED, ""))
        worker.start()

    def _queue_progress(self, jid: int, percent: int) -> None:
        self._jobs_update(getattr(self, "_qjob", None), percent)
        self.queue.set_progress(jid, percent)
        self.progress.setValue(percent)
        row = self.queue.index(jid)
        if row >= 0 and self.queue_list.item(row) is not None:
            self.queue_list.item(row).setText(self.queue.items[row].label())

    def _queue_finished(self, jid: int, status: str, message: str) -> None:
        self._jobs_finish(getattr(self, "_qjob", None), status if status in ("done", "failed", "cancelled") else "done",
                          message if status == FAILED else "")
        if status == DONE:
            self.result_path = message
            logging.info("Cola: exportación terminada: %s", message)
        elif status == FAILED:
            logging.error("Cola: exportación fallida: %s", message)
        self._run_queue_item(self.queue.finish(jid, status, message))

    def _on_stats(self, st: dict) -> None:
        self.status.setText(f"Fotograma {st['done']}/{st['total']} · {st['fps']:.1f} fps · "
                            f"quedan {fmt_clock(st['eta'])}")

    def _jobs_start(self, name: str, cancel):
        board = getattr(self.parent(), "jobs", None)
        return board.start("Exportar " + name, cancel) if board is not None else None

    def _jobs_update(self, jid, value: int) -> None:
        board = getattr(self.parent(), "jobs", None)
        if board is not None and jid is not None:
            board.update(jid, value)

    def _jobs_finish(self, jid, status: str, message: str = "") -> None:
        board = getattr(self.parent(), "jobs", None)
        if board is not None and jid is not None:
            board.finish(jid, status, message)

    def _on_done(self, path: str) -> None:
        self._jobs_finish(getattr(self, "_job_id", None), "done")
        self.result_path = path
        self.progress.setValue(100)
        self.status.setText(f"✔ Listo: {path}")
        self._set_busy(False)
        self.btn_export.setText("Exportar otra vez")
        self.btn_folder.show()
        logging.info("Exportación terminada: %s", path)

    def _on_failed(self, message: str) -> None:
        self._jobs_finish(getattr(self, "_job_id", None), "failed", message)
        self.status.setText("✖ No se pudo exportar.")
        self._set_busy(False)
        logging.error("Exportación fallida: %s", message)
        QMessageBox.critical(self, "Error al exportar", message)

    def _on_cancelled(self) -> None:
        self._jobs_finish(getattr(self, "_job_id", None), "cancelled")
        self.progress.setValue(0)
        self.status.setText("Exportación cancelada.")
        self._set_busy(False)

    def _cancel_clicked(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancel()
            self.btn_cancel.setEnabled(False)
            self.btn_cancel.setText("Cancelando…")
        elif self.qworker is not None and self.qworker.isRunning():
            self._queue_stop()
            self.btn_cancel.setEnabled(False)
            self.btn_cancel.setText("Cancelando…")
        else:
            self.reject()

    def _open_folder(self) -> None:
        if self.result_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(os.path.abspath(self.result_path))))

    def reject(self) -> None:
        self.queue.stop()
        for w in (self.worker, self.qworker):
            if w is not None and w.isRunning():
                w.cancel()
                w.wait(10000)
        super().reject()


# --------------------------------------------------------------------------
# Información, atajos y acerca de
# --------------------------------------------------------------------------

def show_media_info(parent: QWidget, controller: Controller, path: str) -> None:
    try:
        info = controller.info(path)
    except EditorError as exc:
        QMessageBox.warning(parent, APP_TITLE, str(exc))
        return
    dialog = QDialog(parent)
    dialog.setWindowTitle(f"Información del medio — {APP_TITLE}")
    dialog.resize(520, 300)
    form = QFormLayout(dialog)

    def row(label: str, value: str) -> None:
        text = QLabel(value)
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addRow(f"<b>{label}</b>", text)

    row("Archivo:", os.path.basename(path))
    row("Ruta:", os.path.abspath(path))
    try:
        row("Tamaño:", f"{os.path.getsize(path) / (1024 * 1024):.2f} MB")
        row("Creado:", datetime.datetime.fromtimestamp(os.path.getctime(path)).strftime("%Y-%m-%d %H:%M"))
    except OSError:
        row("Tamaño:", "N/D")
    row("Duración:", fmt_clock(info.duration) if info.duration > 0 else "N/D")
    row("Video:", f"{info.width}×{info.height} · {info.fps:.2f} fps" if info.has_video else "no")
    row("Audio:", "sí" if info.has_audio else "no")
    close = QPushButton("Cerrar")
    close.clicked.connect(dialog.accept)
    form.addRow(close)
    dialog.exec()


SHORTCUTS = [
    ("Reproducción", [
        ("Espacio", "Reproducir / pausar (en el monitor donde esté el foco)"),
        ("J / K / L", "Atrás / detener / adelante (repetir J o L = 2×, 4×, 8×; en Origen: L reproduce, J retrocede 5 s)"),
        ("← / →", "Un fotograma (en el monitor de origen: 5 segundos)"),
        ("Mayús + ← / →", "Cinco fotogramas (en Origen: 1 segundo)"),
        ("↑ / ↓", "Edición anterior / siguiente"),
        ("Inicio / Fin", "Ir al principio / al final de la secuencia"),
        ("F", "Fotograma de coincidencia: abre en Origen el clip bajo el cabezal"),
        ("Ctrl + `", "Pantalla completa del monitor activo"),
        ("Ctrl + Mayús + E", "Exportar fotograma"),
    ]),
    ("Edición", [
        ("V / C", "Herramienta de selección / cuchilla"),
        ("S", "Activar / desactivar el imán"),
        ("Ctrl + K", "Añadir edición (cortar) en el cabezal"),
        ("Ctrl + Mayús + K", "Añadir edición a todas las pistas"),
        ("Q / W", "Recorte ripple: anterior / siguiente hasta el cabezal"),
        ("E", "Extender la edición seleccionada hasta el cabezal"),
        ("Supr  ·  Mayús + Supr", "Borrar  ·  borrar y cerrar el hueco (ripple)"),
        ("; / '", "Levantar / extraer lo marcado entre entrada y salida"),
        ("Ctrl + L", "Enlazar / desenlazar video y audio"),
        ("Mayús + E", "Activar / desactivar clip"),
        ("Ctrl + Z / Ctrl + Mayús + Z", "Deshacer / rehacer"),
        ("Ctrl + C / X / V", "Copiar / cortar / pegar"),
        ("Ctrl + Mayús + V", "Pegar insertando (empuja lo que sigue)"),
        ("Ctrl + A  ·  Ctrl + Mayús + A", "Seleccionar todo  ·  deseleccionar"),
        ("T", "Añadir un texto en el cabezal"),
        ("= / −  ·  \\", "Acercar / alejar  ·  ajustar la secuencia al ancho"),
    ]),
    ("Marcas y marcadores", [
        ("I / O", "Marcar entrada / salida (en Origen o en la Secuencia, según el panel enfocado)"),
        ("X  ·  /", "Marcar el clip  ·  marcar la selección"),
        ("Mayús + I / Mayús + O", "Ir a la entrada / a la salida"),
        ("Ctrl + Mayús + I / O / X", "Borrar la entrada / la salida / ambas"),
        ("M", "Añadir marcador en el cabezal"),
        ("Mayús + M  ·  Ctrl + Mayús + M", "Marcador siguiente  ·  anterior"),
        ("Ctrl + Alt + M  ·  Ctrl + Alt + Mayús + M", "Borrar el marcador del cabezal  ·  borrarlos todos"),
        (", / .", "Insertar / sobrescribir el origen en el cabezal"),
    ]),
    ("Ventana", [
        ("Mayús + 1 / 2 / 3 / 4 / 5", "Proyecto / Origen / Secuencia / Programa / Controles del clip"),
        ("F1", "Esta ayuda"),
    ]),
    ("Proyecto", [
        ("Ctrl + Alt + N  ·  Ctrl + O", "Nuevo proyecto  ·  abrir"),
        ("Ctrl + S  ·  Ctrl + Mayús + S", "Guardar  ·  guardar como"),
        ("Ctrl + I", "Importar"),
        ("Ctrl + M", "Exportar medios"),
        ("Ctrl + ,", "Preferencias"),
    ]),
]


class ShortcutsDialog(QDialog):
    """Lista de todas las acciones con su atajo editable. Avisa de los atajos repetidos antes de aceptar."""

    def __init__(self, parent, entries, defaults):
        super().__init__(parent)
        from PySide6.QtGui import QKeySequence
        from PySide6.QtWidgets import QHeaderView, QKeySequenceEdit, QTableWidget, QTableWidgetItem
        from . import shortcuts_logic as sl
        self.sl, self.defaults = sl, defaults
        self.setWindowTitle("Personalizar atajos de teclado")
        self.resize(640, 560)
        self.ids = [i for i, _label, _keys in entries]
        self.table = QTableWidget(len(entries), 3)
        self.table.setHorizontalHeaderLabels(["Menú", "Acción", "Atajo"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.edits = {}
        for row, (ident, label, keys) in enumerate(entries):
            menu, _, name = ident.partition("/")
            for col, text in ((0, menu), (1, name)):
                it = QTableWidgetItem(text)
                it.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self.table.setItem(row, col, it)
            ed = QKeySequenceEdit(QKeySequence(keys[0]) if keys else QKeySequence())
            self.edits[ident] = ed
            self.table.setCellWidget(row, 2, ed)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Buscar acción…")
        self.filter.textChanged.connect(self._filter)
        btn_reset = QPushButton("Restablecer todos")
        btn_reset.clicked.connect(self._reset_all)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.filter)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(btn_reset)
        row.addStretch(1)
        row.addWidget(buttons)
        lay.addLayout(row)

    def _filter(self, text: str) -> None:
        text = text.lower()
        for r, ident in enumerate(self.ids):
            self.table.setRowHidden(r, bool(text) and text not in ident.lower())

    def _reset_all(self) -> None:
        from PySide6.QtGui import QKeySequence
        for ident, ed in self.edits.items():
            keys = self.defaults.get(ident, [])
            ed.setKeySequence(QKeySequence(keys[0]) if keys else QKeySequence())

    def current(self):
        """{acción: [atajos]}: el atajo principal editado más los alternativos de fábrica que no se tocaron."""
        out = {}
        for ident, ed in self.edits.items():
            main = ed.keySequence().toString()
            base = self.defaults.get(ident, [])
            extra = [k for k in base[1:]] if main == (base[0] if base else "") else []
            out[ident] = self.sl.normalize(([main] if main else []) + extra)
        return out

    def _accept(self) -> None:
        clash = self.sl.conflicts(self.current())
        if clash:
            lines = "\n".join(f"{k}: " + ", ".join(v) for k, v in list(clash.items())[:8])
            if QMessageBox.question(self, "Atajos repetidos", f"Estos atajos están en más de una acción:\n\n{lines}\n\n"
                                    "¿Guardar igualmente? (con un atajo repetido ninguna de las acciones se activa).") \
                    != QMessageBox.StandardButton.Yes:
                return
        self.accept()


def show_shortcuts(parent: QWidget) -> None:
    html = ["<h3>Atajos de teclado</h3>"]
    for title, rows in SHORTCUTS:
        html.append(f"<p><b>{title}</b></p><table cellpadding='3'>")
        for keys, text in rows:
            html.append(f"<tr><td><code>{keys}</code></td><td>&nbsp;&nbsp;{text}</td></tr>")
        html.append("</table>")
    box = QMessageBox(parent)
    box.setWindowTitle("Atajos de teclado")
    box.setTextFormat(Qt.TextFormat.RichText)
    box.setText("".join(html))
    box.exec()


def show_about(parent: QWidget) -> None:
    from . import branding
    box = QMessageBox(parent)
    box.setWindowTitle(f"Acerca de {APP_TITLE}")
    logo = branding.asset_path("logo.png")
    if logo:
        from PySide6.QtGui import QPixmap
        box.setIconPixmap(QPixmap(logo).scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))
    box.setTextFormat(Qt.TextFormat.RichText)
    box.setText(
        f"<h3>{APP_TITLE} <span style='color:#f5c400'>{branding.VERSION_LABEL}</span></h3>"
        f"<p><b>Creado y desarrollado por:</b> César Neftalí Ureña<br>{branding.COPYRIGHT}<br><span style='color:#8a8a93'>Sello: {branding.BRAND}</span></p>"
        "<hr>"
        "<p>Editor de video multipista con la disposición de un editor profesional: monitores de "
        "<b>origen</b> y <b>programa</b>, panel <b>Proyecto</b>, <b>Controles del clip</b> y <b>Secuencia</b>.</p>"
        "<ul>"
        "<li>Línea de tiempo con pistas de video y audio (puedes añadir más), cuchilla, imán, recorte y ripple.</li>"
        "<li>Monitores de origen (marcas I/O, insertar y sobrescribir) y de programa, con proxies.</li>"
        "<li>Textos, imágenes, subtítulos .srt, fundidos, velocidad, opacidad y volumen.</li>"
        "<li>Exportación H.264 / H.265 / AV1 con NVENC (GPU NVIDIA) o CPU, y formato propio .cat.</li>"
        "</ul>"
        "<p>La vista previa es aproximada; la exportación es la que manda.</p>")
    box.exec()
