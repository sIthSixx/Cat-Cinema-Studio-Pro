"""Arranque de Cat Cinema Studio Pro: registro de errores, FFmpeg, ventana principal."""
from __future__ import annotations

import logging
import os
import shutil
import sys
import traceback
from typing import List, Optional

_reporting = False


def _prepare_ffmpeg_path(base: str) -> None:
    """Si FFmpeg no está en el PATH pero hay una copia junto al programa, la usa."""
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    if getattr(sys, "frozen", False):                  # versión empaquetada: usa el FFmpeg que viene en la carpeta ffmpeg\
        bundled = os.path.join(os.path.dirname(sys.executable), "ffmpeg")
        if os.path.isfile(os.path.join(bundled, exe)):
            os.environ["PATH"] = bundled + os.pathsep + os.environ.get("PATH", "")
            logging.info("Usando FFmpeg incluido en %s", bundled)
            return
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return
    for folder in (base, os.path.join(base, "ffmpeg"), os.path.join(base, "ffmpeg", "bin"), os.path.join(base, "bin")):
        if os.path.isfile(os.path.join(folder, exe)):
            os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
            logging.info("Usando FFmpeg de %s", folder)
            return


def install_qt_spanish(app):
    """Los textos propios de Qt también en español: Sí/No/Cancelar/Guardar de los avisos, Deshacer/Copiar/Pegar del
    clic derecho en los campos de texto, «Cerrar pestaña»… Devuelve el traductor instalado (o None)."""
    from PySide6.QtCore import QLibraryInfo, QTranslator
    folders = [QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)]
    try:
        import PySide6
        folders.append(os.path.join(os.path.dirname(PySide6.__file__), "translations"))   # versión empaquetada
    except Exception:                                  # noqa: BLE001
        pass
    for folder in folders:
        tr = QTranslator(app)
        if folder and tr.load("qtbase_es", folder):
            app.installTranslator(tr)
            return tr
    logging.info("Sin la traducción de Qt al español (se ven en inglés los botones de los avisos)")
    return None


def _ffmpeg_missing() -> bool:
    return not (shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _install_excepthook() -> None:
    """Un error dentro de un botón o atajo se anota en el log y se muestra, sin cerrar el programa."""
    from PySide6.QtWidgets import QApplication, QMessageBox

    def hook(exc_type, exc, tb) -> None:
        global _reporting
        logging.error("Error no controlado", exc_info=(exc_type, exc, tb))
        traceback.print_exception(exc_type, exc, tb)
        if _reporting or QApplication.instance() is None:
            return
        _reporting = True
        try:
            QMessageBox.critical(None, "Cat Cinema Studio Pro",
                                 f"Ocurrió un error inesperado:\n\n{exc_type.__name__}: {exc}\n\n"
                                 "Quedó anotado en cat_cinema_studio_pro.log. Si guardaste el proyecto, tu trabajo está a salvo.")
        finally:
            _reporting = False

    sys.excepthook = hook


def _make_splash(app):
    """Pantalla de inicio con el arte de César. El estado de carga se dibuja encima, en el lugar donde el arte tenía
    «Loading workspace…» (ya borrado del PNG). None si no hay arte."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
    from PySide6.QtWidgets import QSplashScreen

    from . import branding
    path = branding.asset_path("splash.png")
    if not path:
        return None
    pix = QPixmap(path)
    if pix.isNull():
        return None
    screen = app.primaryScreen()
    if screen is not None:                              # que quepa en pantallas chicas
        avail = screen.availableGeometry()
        limit_w, limit_h = int(avail.width() * 0.8), int(avail.height() * 0.8)
        if pix.width() > limit_w or pix.height() > limit_h:
            pix = pix.scaled(limit_w, limit_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    w, h = pix.width(), pix.height()

    class CatSplash(QSplashScreen):
        status = ""

        def drawContents(self, painter: QPainter) -> None:
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            mono = QFont("Consolas")
            mono.setStyleHint(QFont.StyleHint.Monospace)
            mono.setPixelSize(max(11, int(h * 0.017)))
            painter.setFont(mono)
            painter.setPen(QColor(170, 160, 235))
            painter.drawText(QRect(int(w * 0.036), int(h * 0.885), int(w * 0.5), int(h * 0.05)),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.status)
            small = QFont(mono)
            small.setPixelSize(max(10, int(h * 0.014)))
            painter.setFont(small)
            painter.setPen(QColor(120, 112, 170))
            painter.drawText(QRect(int(w * 0.45), int(h * 0.93), int(w * 0.5), int(h * 0.04)),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             f"{branding.VERSION_LABEL}  ·  {branding.CREDITS}")

    splash = CatSplash(pix)
    splash.show()
    _splash_message(splash, app, branding.SPLASH_STEPS[0])
    return splash


def _splash_message(splash, app, text: str) -> None:
    if splash is None:
        return
    splash.status = text
    splash.repaint()
    app.processEvents()


def run(argv: Optional[List[str]] = None) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    from . import branding
    from .studio_state import app_data_dir

    argv = list(sys.argv if argv is None else argv)
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    exe_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else base
    selftest = os.environ.get("CAT_CINEMA_SELFTEST") == "1"
    if selftest:                                           # la prueba no toca los ajustes del usuario
        import tempfile
        data_dir = tempfile.mkdtemp(prefix="catcinema_selftest_")
    else:
        data_dir = app_data_dir(exe_dir=exe_dir)           # con portable.txt junto al .exe: carpeta «datos» al lado
    logging.basicConfig(filename=os.path.join(data_dir, "cat_cinema_studio_pro.log"), level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s", encoding="utf-8")
    _prepare_ffmpeg_path(base)

    app = QApplication(argv)
    # Estilo base fijo: el de Windows 11 (Qt 6.7+) ignora parte de la hoja de estilo (cajas numéricas, fondos)
    # y cambiaría según la versión de Windows. Fusion respeta todos los colores del tema.
    app.setStyle("Fusion")
    install_qt_spanish(app)
    app.setApplicationName("Cat Cinema Studio Pro")
    app.setOrganizationName("César Ureña")
    icon = branding.window_icon_path()
    if icon:
        app.setWindowIcon(QIcon(icon))
    _install_excepthook()

    splash = _make_splash(app)
    _splash_message(splash, app, branding.SPLASH_STEPS[1])
    from .main_window import MainWindow                      # la ventana tarda en construirse: la pantalla ya está visible

    window = MainWindow(data_dir, icon)
    _splash_message(splash, app, branding.SPLASH_STEPS[-1])
    window.show()
    window.open_arguments(argv[1:])
    if splash is not None:
        splash.finish(window)
    if not selftest:
        from PySide6.QtCore import QTimer
        QTimer.singleShot(700, window.offer_recovery)       # ¿la vez anterior se cerró mal? ofrece su copia automática

    if selftest:
        from .selftest import schedule
        schedule(app, window, data_dir)
    elif _ffmpeg_missing():
        def warn() -> None:
            QMessageBox.warning(
                window, "Cat Cinema Studio Pro — falta FFmpeg",
                "No encontré FFmpeg. Puedes editar, pero las miniaturas, las ondas de audio y la "
                "exportación lo necesitan.\n\n"
                "Instálalo con:\n"
                "  Windows:  winget install ffmpeg\n"
                "  Mac:      brew install ffmpeg\n"
                "  Linux:    sudo apt install ffmpeg\n\n"
                "Después cierra y vuelve a abrir el programa. (También sirve copiar ffmpeg.exe y ffprobe.exe "
                "en la carpeta «ffmpeg» junto a cat_cinema_studio_pro.py.)")
        QTimer.singleShot(500, warn)

    return app.exec()
