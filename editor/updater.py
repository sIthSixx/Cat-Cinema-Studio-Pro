"""Actualización automática desde GitHub Releases, sin servidor propio ni cuenta.

- UpdateChecker pregunta por la última versión publicada.
- UpdateDownloader descarga el instalador y comprueba su tamaño y su huella SHA-256. Si la descarga se corta, el
  siguiente intento sigue donde se quedó (el instalador pesa más de 1 GB, con los modelos de Cat AI dentro), y si ya
  estaba descargado y verificado no se vuelve a bajar.
- launch_installer lo abre en modo silencioso: cierra el programa, lo actualiza en su sitio y lo vuelve a abrir.
- clean_downloads borra al arrancar los instaladores ya usados, para que no se acumulen gigas en el disco.
Todo el aviso se muestra en la barra superior (botón junto a Exportar), nunca en una ventana emergente.
Desde la 2.0 es el camino por el que llegan todos los parches: no puede romperse.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from typing import Optional, Tuple

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

REPO = "sIthSixx/Cat-Cinema-Studio-Pro"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
USER_AGENT = "CatCinemaStudioPro-Updater"


def version_tuple(text: str) -> Tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", text or "")[:4])


def is_newer(remote: str, local: str) -> bool:
    """¿La versión publicada es más nueva? Compara número a número: «2.0» > «1.05», «2.0.1» > «2.0»."""
    a, b = version_tuple(remote), version_tuple(local)
    if not a or not b:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def install_dir() -> Optional[str]:
    """Carpeta del programa si se instaló con el instalador (se puede actualizar solo); si no, None (portable o código)."""
    if not getattr(sys, "frozen", False):
        return None
    folder = os.path.dirname(sys.executable)
    return folder if os.path.exists(os.path.join(folder, "unins000.exe")) else None


def can_auto_check() -> bool:
    """Solo el programa compilado pregunta solo al arrancar (al trabajar con el código no se conecta a nada)."""
    return bool(getattr(sys, "frozen", False))


def pick_assets(data: dict) -> dict:
    """De la respuesta de GitHub saca la versión, la página y los archivos instalador (.exe) y portable (.zip)."""
    tag = str(data.get("tag_name", ""))
    info = {"version": ".".join(str(n) for n in version_tuple(tag)), "tag": tag,
            "page": data.get("html_url") or RELEASES_PAGE, "notes": data.get("body") or "",
            "installer": None, "portable": None}
    for asset in data.get("assets", []) or []:
        name = str(asset.get("name", ""))
        digest = str(asset.get("digest") or "")
        entry = {"name": name, "url": asset.get("browser_download_url"), "size": int(asset.get("size") or 0),
                 "sha256": digest[7:].lower() if digest.startswith("sha256:") else ""}
        low = name.lower()
        if low.endswith("_instalador.exe") or low.endswith("_installer.exe"):
            info["installer"] = entry
        elif low.endswith("_portable.zip"):
            info["portable"] = entry
    return info


_VERSION_IN_NAME = re.compile(r"_v(\d+(?:\.\d+)*)_", re.IGNORECASE)


def clean_downloads(folder: str, current_version: str) -> int:
    """Borra los instaladores de esta versión o de las anteriores (ya instalados). Los de una versión más nueva se
    quedan: se retoman o se instalan sin volver a bajarlos. Devuelve cuántos archivos borró."""
    try:
        names = os.listdir(folder)
    except OSError:
        return 0
    removed = 0
    for name in names:
        found = _VERSION_IN_NAME.search(name)
        if found and is_newer(found.group(1), current_version):
            continue
        try:
            os.remove(os.path.join(folder, name))
            removed += 1
        except OSError:
            pass
    return removed


def _sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _request(url: str, timeout_ms: int) -> QNetworkRequest:
    req = QNetworkRequest(QUrl(url))
    req.setRawHeader(b"User-Agent", USER_AGENT.encode())
    req.setTransferTimeout(timeout_ms)
    req.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                     QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
    return req


class UpdateChecker(QObject):
    available = Signal(dict)      # hay versión nueva (ver pick_assets)
    up_to_date = Signal(str)      # etiqueta de la última versión publicada
    failed = Signal(str)

    def __init__(self, current_version: str, parent=None):
        super().__init__(parent)
        self.current = current_version
        self.nam = QNetworkAccessManager(self)
        self.busy = False

    def check(self) -> None:
        if self.busy:
            return
        self.busy = True
        req = _request(f"https://api.github.com/repos/{REPO}/releases/latest", 15000)
        req.setRawHeader(b"Accept", b"application/vnd.github+json")
        reply = self.nam.get(req)
        reply.finished.connect(lambda: self._done(reply))

    def _done(self, reply: QNetworkReply) -> None:
        self.busy = False
        reply.deleteLater()
        if reply.error() != QNetworkReply.NetworkError.NoError:
            self.failed.emit(reply.errorString())
            return
        try:
            data = json.loads(bytes(reply.readAll()).decode("utf-8"))
        except ValueError as exc:
            self.failed.emit(f"Respuesta no válida: {exc}")
            return
        tag = str(data.get("tag_name", ""))
        if is_newer(tag, self.current):
            self.available.emit(pick_assets(data))
        else:
            self.up_to_date.emit(tag)


class UpdateDownloader(QObject):
    progress = Signal(int, int)   # recibido, total
    finished = Signal(str)        # ruta del archivo ya verificado
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.nam = QNetworkAccessManager(self)
        self.reply: Optional[QNetworkReply] = None
        self.fh = None

    @property
    def running(self) -> bool:
        return self.reply is not None

    def start(self, asset: dict, dest_dir: str) -> None:
        os.makedirs(dest_dir, exist_ok=True)
        self.asset = asset
        self.final_path = os.path.join(dest_dir, os.path.basename(asset["name"]))
        self.part_path = self.final_path + ".part"
        self.total = int(asset.get("size") or 0)
        sha = asset.get("sha256") or ""
        if os.path.isfile(self.final_path):
            if (self.total and sha and os.path.getsize(self.final_path) == self.total
                    and _sha256_of(self.final_path) == sha):
                QTimer.singleShot(0, lambda: self.finished.emit(self.final_path))     # ya descargado y verificado
                return
            try:
                os.remove(self.final_path)
            except OSError:
                pass
        self.hasher = hashlib.sha256()
        self.received = 0
        req = _request(asset["url"], 60000)
        if self.total and os.path.isfile(self.part_path) and 0 < os.path.getsize(self.part_path) < self.total:
            with open(self.part_path, "rb") as fh:                  # se cortó: sigue donde se quedó
                for block in iter(lambda: fh.read(1 << 20), b""):
                    self.hasher.update(block)
                    self.received += len(block)
            req.setRawHeader(b"Range", f"bytes={self.received}-".encode())
        self.resuming = self.received > 0
        self.fh = open(self.part_path, "ab" if self.resuming else "wb")
        self.reply = self.nam.get(req)
        self.reply.readyRead.connect(self._read)
        if not self.total:
            self.reply.downloadProgress.connect(lambda r, t: self.progress.emit(int(r), int(t)))
        self.reply.finished.connect(self._done)

    def cancel(self) -> None:
        if self.reply is not None:
            self.reply.abort()

    def _check_resume(self, reply: QNetworkReply) -> None:
        """Si se pidió seguir y el servidor manda el archivo entero (no «206»), se empieza de cero."""
        if self.resuming:
            self.resuming = False
            if reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) != 206:
                self.fh.seek(0)
                self.fh.truncate()
                self.hasher = hashlib.sha256()
                self.received = 0

    def _write(self, data: bytes) -> None:
        if data:
            self.fh.write(data)
            self.hasher.update(data)
            self.received += len(data)

    def _read(self) -> None:
        if self.reply is not None:
            self._check_resume(self.reply)
            self._write(bytes(self.reply.readAll()))
            if self.total:
                self.progress.emit(self.received, self.total)

    def _fail(self, message: str, keep_part: bool = False) -> None:
        if not keep_part:
            try:
                os.remove(self.part_path)
            except OSError:
                pass
        self.failed.emit(message)

    def _done(self) -> None:
        reply, self.reply = self.reply, None
        ok = reply.error() == QNetworkReply.NetworkError.NoError
        if ok:
            self._check_resume(reply)
            self._write(bytes(reply.readAll()))
        self.fh.close()
        reply.deleteLater()
        if not ok:
            self._fail(reply.errorString(), keep_part=True)        # el próximo intento sigue desde aquí
            return
        expected = self.asset.get("size") or 0
        if expected and self.received != expected:
            self._fail(f"Descarga incompleta ({self.received} de {expected} bytes).")
            return
        sha = self.asset.get("sha256")
        if sha and self.hasher.hexdigest() != sha:
            self._fail("El archivo descargado no coincide con el publicado (SHA-256).")
            return
        try:
            os.replace(self.part_path, self.final_path)
        except OSError as exc:
            self._fail(str(exc))
            return
        self.finished.emit(self.final_path)


def launch_installer(path: str, current_install_dir: Optional[str] = None) -> None:
    """Abre el instalador en modo silencioso (Windows pide permiso si hace falta). OSError si el usuario lo cancela."""
    args = "/SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS"
    program_files = [os.environ.get(k, "").lower() for k in ("ProgramFiles", "ProgramFiles(x86)")]
    if current_install_dir and not any(pf and current_install_dir.lower().startswith(pf) for pf in program_files):
        args += " /CURRENTUSER"
    os.startfile(path, "open", args)       # noqa: S606 - el archivo ya se verificó con su SHA-256
