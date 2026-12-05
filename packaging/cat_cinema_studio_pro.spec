# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: compila Cat Cinema Studio Pro como carpeta con "Cat Cinema Studio Pro.exe".
# Uso (desde la raíz del proyecto):  pyinstaller --noconfirm packaging/cat_cinema_studio_pro.spec
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

a = Analysis(
    [os.path.join(ROOT, "cat_cinema_studio_pro.py")],
    pathex=[ROOT],
    datas=[
        (os.path.join(ROOT, "assets"), "assets"),
        (os.path.join(ROOT, "plugins"), "plugins"),
    ],
    hiddenimports=["PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtSvg"],
    excludes=["torch", "basicsr", "realesrgan", "tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Cat Cinema Studio Pro",
    icon=os.path.join(ROOT, "assets", "icon.ico"),
    console=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Cat Cinema Studio Pro")
