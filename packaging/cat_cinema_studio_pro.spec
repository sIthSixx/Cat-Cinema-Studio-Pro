# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: compila Cat Cinema Studio Pro como carpeta con "Cat Cinema Studio Pro.exe".
# Uso (desde la raíz del proyecto):  pyinstaller --noconfirm packaging/cat_cinema_studio_pro.spec
# La versión del .exe (Propiedades → Detalles) sale de VERSION en editor/branding.py.
import os
import re

from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                 VarFileInfo, VarStruct, VSVersionInfo)

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
NAME = "Cat Cinema Studio Pro"

with open(os.path.join(ROOT, "editor", "branding.py"), encoding="utf-8") as fh:
    VERSION = re.search(r'^VERSION = "([^"]+)"', fh.read(), re.M).group(1)
nums = tuple((list(int(n) for n in re.findall(r"\d+", VERSION)) + [0, 0, 0, 0])[:4])

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=nums, prodvers=nums),
    kids=[
        StringFileInfo([StringTable("0C0A04B0", [               # español, Unicode
            StringStruct("CompanyName", "César Neftalí Ureña · Kimera Studios"),
            StringStruct("FileDescription", NAME),
            StringStruct("FileVersion", VERSION),
            StringStruct("InternalName", NAME),
            StringStruct("LegalCopyright", "© 2026 César Neftalí Ureña · GPL-3.0-or-later"),
            StringStruct("OriginalFilename", NAME + ".exe"),
            StringStruct("ProductName", NAME),
            StringStruct("ProductVersion", VERSION),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0C0A, 1200])]),
    ],
)

# Módulos de Qt que el editor no usa (solo QtCore, QtGui, QtWidgets, QtMultimedia, QtMultimediaWidgets y QtSvg):
# dejarlos fuera ahorra espacio en el instalador y en la versión portable.
QT_UNUSED = ["QtWebEngineCore", "QtWebEngineWidgets", "QtWebEngineQuick", "QtWebChannel", "QtWebSockets", "QtPdf",
             "QtPdfWidgets", "QtQml", "QtQuick", "QtQuick3D", "QtQuickWidgets", "QtQuickControls2", "Qt3DCore",
             "Qt3DRender", "Qt3DExtras", "Qt3DInput", "Qt3DLogic", "Qt3DAnimation", "QtCharts", "QtDataVisualization",
             "QtGraphs", "QtBluetooth", "QtNfc", "QtPositioning", "QtLocation", "QtSensors", "QtSerialPort",
             "QtSerialBus", "QtSql", "QtTest", "QtDesigner", "QtHelp", "QtUiTools", "QtRemoteObjects", "QtScxml",
             "QtStateMachine", "QtTextToSpeech", "QtSpatialAudio", "QtHttpServer", "QtNetworkAuth", "QtOpenGLWidgets",
             "QtXml", "QtConcurrent", "QtDBus", "QtAxContainer"]

a = Analysis(
    [os.path.join(ROOT, "cat_cinema_studio_pro.py")],
    pathex=[ROOT],
    datas=[
        (os.path.join(ROOT, "assets"), "assets"),
        (os.path.join(ROOT, "plugins"), "plugins"),
        (os.path.join(ROOT, "docs", "PLUGINS.md"), "docs"),
        (os.path.join(ROOT, "docs", "AGENTES_IA.md"), "docs"),
    ],
    hiddenimports=["PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtSvg"],
    excludes=["torch", "basicsr", "realesrgan", "tkinter", "matplotlib", "IPython"] + ["PySide6." + m for m in QT_UNUSED],
)

# Los plugins de Qt arrastran librerías que el editor nunca carga (PDF, QML/Quick, teclado virtual), y OpenCV trae
# su propio FFmpeg (el editor solo le pide redimensionar, desenfocar y limpiar ruido; los videos los lee FFmpeg).
DROP = re.compile(r"(Qt6(Pdf|Qml\w*|Quick\w*|VirtualKeyboard\w*)\.dll"
                  r"|plugins[\\/](platforminputcontexts|qmltooling|generic|networkinformation)[\\/]"
                  r"|plugins[\\/]imageformats[\\/]qpdf"
                  r"|opencv_videoio_ffmpeg\w*\.dll"
                  r"|translations[\\/](?!qt(base)?_(es|en)\.qm))", re.I)
a.binaries = [b for b in a.binaries if not DROP.search(b[0])]
a.datas = [d for d in a.datas if not DROP.search(d[0])]

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    icon=os.path.join(ROOT, "assets", "icon.ico"),
    version=version_info,
    console=False,
)
# catcinema-mcp.exe: el puente stdio para apps de IA que abren un programa (Herramientas → Conexión para agentes).
# Solo biblioteca estándar, de consola (habla por stdin/stdout); pesa poco.
mcp_a = Analysis([os.path.join(ROOT, "catcinema_mcp.py")], pathex=[ROOT],
                 excludes=["PySide6", "editor", "pyedit", "numpy", "cv2", "onnxruntime", "tkinter", "torch"])
mcp_exe = EXE(PYZ(mcp_a.pure), mcp_a.scripts, [], exclude_binaries=True, name="catcinema-mcp",
              icon=os.path.join(ROOT, "assets", "icon.ico"), version=version_info, console=True)
coll = COLLECT(exe, a.binaries, a.datas, mcp_exe, mcp_a.binaries, mcp_a.datas, name=NAME)
