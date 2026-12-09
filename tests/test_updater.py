"""Actualizador: comparar versiones y elegir los archivos de la publicación (sin conectarse a nada)."""
import unittest

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan este archivo
    raise unittest.SkipTest("PySide6 no está instalado")

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import updater  # noqa: E402


class Versions(unittest.TestCase):
    def test_newer(self):
        self.assertTrue(updater.is_newer("v2.0", "1.05"))
        self.assertTrue(updater.is_newer("v2.0.1", "2.0"))
        self.assertFalse(updater.is_newer("v2.0", "2.0"))
        self.assertFalse(updater.is_newer("v1.05", "2.0"))
        self.assertFalse(updater.is_newer("", "2.0"))

    def test_source_checkout_never_checks_alone(self):
        self.assertFalse(updater.can_auto_check())          # al trabajar con el código no se conecta a nada
        self.assertIsNone(updater.install_dir())


class Assets(unittest.TestCase):
    def test_picks_installer_and_portable(self):
        data = {"tag_name": "v2.1", "html_url": "https://example.invalid/r", "assets": [
            {"name": "Cat_Cinema_Studio_Pro_v2.1_Instalador.exe", "browser_download_url": "u1", "size": 10,
             "digest": "sha256:ABC"},
            {"name": "Cat_Cinema_Studio_Pro_v2.1_Portable.zip", "browser_download_url": "u2", "size": 20},
            {"name": "otro.txt", "browser_download_url": "u3"}]}
        info = updater.pick_assets(data)
        self.assertEqual(info["version"], "2.1")
        self.assertEqual(info["installer"]["url"], "u1")
        self.assertEqual(info["installer"]["sha256"], "abc")
        self.assertEqual(info["portable"]["size"], 20)
        self.assertEqual(info["portable"]["sha256"], "")

    def test_release_without_assets(self):
        info = updater.pick_assets({"tag_name": "v3.0"})
        self.assertIsNone(info["installer"])
        self.assertTrue(info["page"].startswith("https://github.com/"))


class CleanDownloads(unittest.TestCase):
    def test_keeps_only_newer_installers(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("Cat_Cinema_Studio_Pro_v2.0_Instalador.exe", "Cat_Cinema_Studio_Pro_v1.05_Instalador.exe",
                         "Cat_Cinema_Studio_Pro_v2.0.1_Instalador.exe.part", "otro.tmp"):
                Path(d, name).write_bytes(b"x")
            self.assertEqual(updater.clean_downloads(d, "2.0"), 3)
            self.assertEqual(os.listdir(d), ["Cat_Cinema_Studio_Pro_v2.0.1_Instalador.exe.part"])
        self.assertEqual(updater.clean_downloads(os.path.join(d, "no_existe"), "2.0"), 0)


class Download(unittest.TestCase):
    """La descarga se verifica, sigue donde se cortó y no se repite si ya está bajada (servidor local de prueba)."""

    @classmethod
    def setUpClass(cls):
        import http.server
        import threading
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.data = os.urandom(3 * 1024 * 1024)
        cls.hits = []
        cls.honor_range = True
        test = cls

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                rng = self.headers.get("Range")
                test.hits.append(rng)
                start = int(rng.split("=")[1].split("-")[0]) if rng and test.honor_range else 0
                body = test.data[start:]
                self.send_response(206 if start else 200)
                if start:
                    self.send_header("Content-Range", f"bytes {start}-{len(test.data) - 1}/{len(test.data)}")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def fetch(self, folder):
        from PySide6.QtCore import QEventLoop, QTimer
        asset = {"name": "Cat_Cinema_Studio_Pro_v9.9_Instalador.exe", "size": len(self.data),
                 "url": f"http://127.0.0.1:{self.server.server_address[1]}/instalador.exe",
                 "sha256": hashlib.sha256(self.data).hexdigest()}
        dl, out, loop = updater.UpdateDownloader(), [], QEventLoop()
        dl.finished.connect(lambda p: (out.append(p), loop.quit()))
        dl.failed.connect(lambda m: (out.append("FALLO " + m), loop.quit()))
        QTimer.singleShot(20000, loop.quit)
        dl.start(asset, folder)
        loop.exec()
        return out[0] if out else "SIN RESPUESTA"

    def test_resume_verify_and_reuse(self):
        with tempfile.TemporaryDirectory() as d:
            part = os.path.join(d, "Cat_Cinema_Studio_Pro_v9.9_Instalador.exe.part")
            Path(part).write_bytes(self.data[:1_000_000])               # una descarga que se cortó
            self.hits.clear()
            path = self.fetch(d)
            self.assertEqual(Path(path).read_bytes(), self.data)
            self.assertEqual(self.hits, ["bytes=1000000-"])             # siguió donde iba, no la bajó entera
            self.hits.clear()
            self.assertEqual(self.fetch(d), path)                       # ya estaba bajada: no se repite
            self.assertEqual(self.hits, [])
            os.remove(path)
            Path(part).write_bytes(self.data[:500_000])
            type(self).honor_range = False                              # un servidor que no sigue: desde cero
            try:
                path = self.fetch(d)
                self.assertEqual(Path(path).read_bytes(), self.data)
            finally:
                type(self).honor_range = True
            os.remove(path)
            Path(part).write_bytes(b"basura" * 1000)                    # un trozo que no es del archivo
            self.assertTrue(self.fetch(d).startswith("FALLO"))           # la huella no cuadra: se rechaza...
            self.assertFalse(os.path.exists(part))                      # ...y el siguiente intento empieza limpio
            self.assertEqual(Path(self.fetch(d)).read_bytes(), self.data)


if __name__ == "__main__":
    unittest.main()
