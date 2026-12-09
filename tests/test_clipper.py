"""Cat Clipper: encuentra los momentos fuertes de un «directo» sintético (picos de volumen conocidos), no los solapa,
deja el pico hacia el 60 %, puntúa lo que se dice, monta con jump cuts, exporta short 9:16 y coloca en la secuencia."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import clipper_export  # noqa: E402
from editor.command_api import CommandAPI  # noqa: E402
from editor.controller import Controller  # noqa: E402
from pyedit import clipper, probe  # noqa: E402

# 150 s: voz tranquila de fondo, dos momentos fuertes (40-44 s y 110-113 s) y un silencio total en 70-80 s
AUDIO = ("0.03*sin(2*PI*220*t)*(1-between(t,70,80))"
         "+0.6*sin(2*PI*440*t)*between(t,40,44)"
         "+0.5*sin(2*PI*660*t)*between(t,110,113)")


class ClipperTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.src = str(cls.dir / "directo.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=192x108:rate=10:duration=150", "-f", "lavfi", "-i",
                        f"aevalsrc='{AUDIO}':s=16000:d=150", "-c:v", "libx264", "-g", "20", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-shortest", cls.src], check=True)
        cls.found, cls.sig = clipper.find(cls.src, "short", count=2, length=20)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_signals(self):
        self.assertAlmostEqual(self.sig.duration, 150, delta=1)
        self.assertAlmostEqual(len(self.sig.db) * clipper.STEP, 150, delta=1.5)
        self.assertTrue(self.sig.motion.max() > 0)
        loud = self.sig.db[int(41 / clipper.STEP)]
        calm = self.sig.db[int(20 / clipper.STEP)]
        silent = self.sig.db[int(75 / clipper.STEP)]
        self.assertGreater(loud, calm + 15)
        self.assertLess(silent, clipper.SILENT_DB)

    def test_finds_the_strong_moments(self):
        self.assertEqual(len(self.found), 2)
        peaks = sorted(h.peak for h in self.found)
        self.assertTrue(39 <= peaks[0] <= 45, peaks)
        self.assertTrue(109 <= peaks[1] <= 114, peaks)
        for h in self.found:
            self.assertTrue(h.start <= h.peak <= h.end)
            self.assertAlmostEqual(h.duration, 20, delta=4)
            self.assertGreater(h.peak - h.start, 0.3 * h.duration)          # se ve lo que lleva al pico
            self.assertTrue(any("volumen" in r for r in h.reasons), h.reasons)
            self.assertTrue(h.title)
        a, b = sorted(self.found, key=lambda h: h.start)
        self.assertLessEqual(a.end, b.start)

    def test_talk_bonus(self):
        bonus, why = clipper.talk_bonus("¡No puede ser! ¡Jajajaja, clipéalo ya!", ["dragón"])
        self.assertGreater(bonus, 1.5)
        self.assertIn("Risas", why)
        self.assertIn("Alguien pide el clip", why)
        self.assertEqual(clipper.talk_bonus("hola a todos, bienvenidos")[0], 0.0)
        self.assertIn("Palabras clave: dragón", clipper.talk_bonus("mira el dragón", ["dragón"])[1])
        self.assertEqual(clipper._title("Bueno. ¡Qué locura lo que acaba de pasar! Seguimos."),
                         "¡Qué locura lo que acaba de pasar!")

    def test_jumpcut_edit_and_short_export(self):
        h = clipper.Highlight(64.0, 86.0, 75.0, 1.0, [], "Prueba")               # contiene el silencio 70-80
        segs = clipper_export.inner_segments(self.src, h.start, h.end)
        self.assertEqual(len(segs), 2)
        self.assertLess(sum(b - a for a, b in segs), 14)
        c, info = clipper_export.edit(self.src, h.start, h.end, "short", jumpcuts=True)
        self.assertEqual((c.project.width, c.project.height), (1080, 1920))
        self.assertEqual(info["cuts"], 1)
        from pyedit import motion
        vids = sorted((x for x in c.project.clips if x.kind == "video"), key=lambda x: x.start)
        s0, s1 = (motion.base_value(v, "scale") for v in vids)
        self.assertAlmostEqual(s1 / s0, 1.15, places=2)                        # zoom alternado en el corte
        files = clipper_export.export(self.src, [h], str(self.dir / "out"), ["short", "horizontal"],
                                      quality="draft")
        self.assertEqual(len(files), 2)
        short, wide = (probe(f["path"]) for f in files)
        self.assertEqual((short.width, short.height), (1080, 1920))
        self.assertEqual((wide.width, wide.height), (192, 108))
        self.assertAlmostEqual(short.duration, info["duration"], delta=0.4)
        self.assertIn("(short)", os.path.basename(files[0]["path"]))

    def test_place_in_sequence_is_one_undo(self):
        c = Controller()
        c.auto_sequence = True
        api = CommandAPI(c)
        moments = [h.as_dict() for h in self.found]
        ids = api.call("clipper_place", {"path": self.src, "moments": moments})
        self.assertEqual(len(c.project.markers), 2)
        self.assertEqual(len([x for x in c.project.clips if x.kind == "video"]), 2)
        self.assertTrue(ids)
        api.call("undo")
        self.assertEqual((len(c.project.clips), len(c.project.markers)), (0, 0))

    def test_agent_commands(self):
        api = CommandAPI(Controller())
        res = api.call("clipper_find", {"path": self.src, "format": "short", "count": 1, "length": 15})
        self.assertEqual(len(res["moments"]), 1)
        self.assertTrue(39 <= res["moments"][0]["peak"] <= 45 or 109 <= res["moments"][0]["peak"] <= 114)


if __name__ == "__main__":
    unittest.main()
