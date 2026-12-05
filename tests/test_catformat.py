"""Formato .cat: argumentos del contenedor y exportación / lectura reales (necesita FFmpeg)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import Project, probe, render_project  # noqa: E402
from pyedit import catformat as cat  # noqa: E402
from pyedit.project import build_render_command  # noqa: E402

FAST = {"crf": 30, "preset": "ultrafast", "scale": 0.25}


class ContainerArgs(unittest.TestCase):
    def test_mp4_keeps_faststart(self):
        self.assertEqual(cat.container_args("a.mp4"), ["-movflags", "+faststart"])

    def test_cat_is_matroska_with_tags(self):
        args = cat.container_args("a.CAT", title="Mi peli", created="2026-10-20T00:00:00Z")
        self.assertEqual(args[:2], ["-f", "matroska"])
        self.assertIn("CAT_FORMAT=1", args)
        self.assertIn("title=Mi peli", args)
        self.assertNotIn("-attach", args)

    def test_embedding_adds_attachment(self):
        args = cat.container_args("a.cat", project_file="/tmp/x.ccsp")
        self.assertEqual(args[args.index("-attach") + 1], "/tmp/x.ccsp")
        self.assertIn(f"filename={cat.EMBEDDED_PROJECT_NAME}", args)


class ReadInfo(unittest.TestCase):
    def test_invalid_file_is_none(self):
        self.assertIsNone(cat.read_info("no_existe.cat", runner=lambda cmd, cwd=None: (_ for _ in ()).throw(RuntimeError("x"))))
        self.assertIsNone(cat.read_info("x.cat", runner=lambda cmd, cwd=None: '{"format": {"format_name": "mov,mp4"}}'))

    def test_plain_mkv_without_cat_tags_is_not_cat(self):
        out = '{"format": {"format_name": "matroska,webm", "tags": {"title": "x"}}, "streams": []}'
        self.assertIsNone(cat.read_info("x.cat", runner=lambda cmd, cwd=None: out))


class RealRoundTrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmp.name)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=640x360:r=25",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(cls.d / "red.mp4")], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def project(self):
        proj = Project(name="Prueba CAT", width=640, height=360, fps=25.0)
        path = str(self.d / "red.mp4")
        proj.insert_media(path, probe(path), 0, 0.0)
        return proj

    def test_render_command_uses_container_args(self):
        proj = self.project()
        with tempfile.TemporaryDirectory() as work:
            cmd, _ = build_render_command(proj, os.path.join(work, "o.cat"), work, embed_project=True)
            self.assertIn("matroska", cmd)
            self.assertIn("-attach", cmd)
            self.assertNotIn("+faststart", cmd)
            cmd, _ = build_render_command(proj, os.path.join(work, "o.mp4"), work, embed_project=True)
            self.assertIn("+faststart", cmd)
            self.assertNotIn("-attach", cmd)

    def test_export_cat_reads_back_and_recovers_project(self):
        out = str(self.d / "salida.cat")
        render_project(self.project(), out, embed_project=True, **FAST)
        info = cat.read_info(out)
        self.assertIsNotNone(info)
        self.assertEqual(info["title"], "Prueba CAT")
        self.assertEqual(info["format"], cat.CAT_FORMAT_VERSION)
        self.assertTrue(info["has_project"])
        self.assertAlmostEqual(probe(out).duration, 2.0, delta=0.2)           # el editor lo lee como cualquier video
        rec = cat.extract_project(out, str(self.d / "recuperado" / "p.ccsp"))
        self.assertTrue(rec and os.path.isfile(rec))
        again = Project.load(rec)
        self.assertEqual(again.name, "Prueba CAT")
        self.assertEqual(len(again.clips), len(self.project().clips))

    def test_cat_without_embedded_project(self):
        out = str(self.d / "sin.cat")
        render_project(self.project(), out, **FAST)
        info = cat.read_info(out)
        self.assertIsNotNone(info)
        self.assertFalse(info["has_project"])
        self.assertIsNone(cat.extract_project(out, str(self.d / "x.ccsp")))

    def test_mp4_is_not_cat(self):
        out = str(self.d / "normal.mp4")
        render_project(self.project(), out, **FAST)
        self.assertIsNone(cat.read_info(out))


if __name__ == "__main__":
    unittest.main()


class ExportNames(unittest.TestCase):
    def test_extension_helpers(self):
        from editor import export_logic as ex
        self.assertEqual(ex.with_extension("C:/v/peli.mp4", ".cat"), "C:/v/peli.cat")
        self.assertEqual(ex.with_extension("C:/v/peli.CAT", ".mp4"), "C:/v/peli.mp4")
        self.assertEqual(ex.with_extension("C:/v/mi.peli", ".cat"), "C:/v/mi.peli.cat")
        self.assertEqual(ex.container_ext(ex.DEFAULT_CONTAINER), ".mp4")
        self.assertEqual(sorted(ex.CONTAINERS.values()), [".cat", ".mp4"])
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(ex.suggest_output("Peli", d, ".cat").endswith("Peli.cat"))

    def test_cat_is_importable_media(self):
        from editor.studio_state import MEDIA_EXTS
        self.assertIn(".cat", MEDIA_EXTS)
