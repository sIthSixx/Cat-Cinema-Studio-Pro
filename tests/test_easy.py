"""EasyCap (animación pop) y EasyCut (montaje automático): la curva, el render de textos animados, la detección de
silencios con audio real generado por FFmpeg y el montaje en el controlador con un solo deshacer."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.controller import Controller  # noqa: E402
from pyedit import Project, easycap, easycut, motion, render_project  # noqa: E402
from pyedit.core import default_font  # noqa: E402
from pyedit.project import build_render_command  # noqa: E402

FAST = dict(preset="ultrafast", crf=30)


def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def bright_pixels(video, t, w=320, h=180):
    """Cuántos píxeles claros tiene el fotograma del segundo t (en gris)."""
    out = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{t}", "-i", video, "-frames:v", "1",
                          "-s", f"{w}x{h}", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, check=True).stdout
    return sum(1 for b in out if b > 128)


class Curve(unittest.TestCase):
    def test_scale_enters_small_bounces_and_settles(self):
        a = {"type": "pop", "pop": 0.2, "fade_out": True}
        self.assertAlmostEqual(easycap.scale_at(a, 0.0, 3.0), easycap.START)
        self.assertAlmostEqual(easycap.scale_at(a, 0.2 * easycap.RISE, 3.0), easycap.PEAK)
        self.assertAlmostEqual(easycap.scale_at(a, 0.2, 3.0), 1.0)
        self.assertAlmostEqual(easycap.scale_at(a, 2.0, 3.0), 1.0)
        self.assertEqual(easycap.scale_at({}, 0.0, 3.0), 1.0)

    def test_alpha_fades_in_and_out(self):
        a = easycap.text_anim(0.2, True)
        self.assertAlmostEqual(easycap.alpha_at(a, 0.0, 3.0), 0.0)
        self.assertAlmostEqual(easycap.alpha_at(a, 1.0, 3.0), 1.0)
        self.assertAlmostEqual(easycap.alpha_at(a, 3.0 - easycap.OUT_TO, 3.0), 0.0)
        no_out = easycap.text_anim(0.2, False)
        self.assertAlmostEqual(easycap.alpha_at(no_out, 2.99, 3.0), 1.0)
        self.assertAlmostEqual(easycap.alpha_at({}, 0.5, 3.0, fade_in=1.0), 0.5)     # fundido normal del clip

    def test_text_anim_is_clamped(self):
        self.assertEqual(easycap.text_anim(5)["pop"], easycap.POP_MAX)
        self.assertEqual(easycap.text_anim(0)["pop"], easycap.POP_MIN)

    def test_expressions_only_when_needed(self):
        self.assertIsNone(easycap.scale_expr({}, 1.0, 2.0))
        self.assertIsNone(easycap.alpha_expr({}, 1.0, 2.0))
        self.assertIn("if(lt(", easycap.scale_expr(easycap.text_anim(), 1.0, 2.0))
        self.assertTrue(easycap.alpha_expr({}, 1.0, 2.0, fade_in=0.5).startswith("clip("))

    def test_split_keeps_the_animation_continuous(self):
        """Partir un texto (cuchilla, exportar un tramo, vista previa desde la mitad) no repite la entrada."""
        p = Project()
        cid = p.add_text(1.0, 2.5, "x")
        p.set_props(cid, anim=easycap.text_anim(0.4, True))
        orig = dict(p.clip(cid).anim)
        right = p.clip(p.split(1.1)[0])
        left = p.clip(cid)
        for u in (0.0, 0.05, 0.09):
            self.assertAlmostEqual(easycap.scale_at(left.anim, u, left.duration), easycap.scale_at(orig, u, 2.5))
        for u in (0.0, 0.1, 0.2, 1.0):
            self.assertAlmostEqual(easycap.scale_at(right.anim, u, right.duration),
                                   easycap.scale_at(orig, u + 0.1, 2.5), places=6)
            self.assertAlmostEqual(easycap.alpha_at(right.anim, u, right.duration),
                                   easycap.alpha_at(orig, u + 0.1, 2.5), places=6)
        self.assertAlmostEqual(easycap.alpha_at(left.anim, 0.099, left.duration), easycap.alpha_at(orig, 0.099, 2.5))
        self.assertFalse(left.anim["fade_out"])                    # el fundido de salida se queda con la derecha
        late = p.clip(p.split(2.0)[0])                              # ya pasó la entrada: sin expresión de escala
        self.assertIsNone(easycap.scale_expr(late.anim, late.start, late.duration))
        crop = p.cropped(1.2, 3.5)                                  # lo mismo que hace la vista previa
        first = min((c for c in crop.clips if c.kind == "text"), key=lambda c: c.start)
        self.assertAlmostEqual(easycap.scale_at(first.anim, 0.0, first.duration), easycap.scale_at(orig, 0.2, 2.5))

    def test_clip_keyframes(self):
        p = Project()
        cid = p.add_text(0.0, 1.0, "x")                         # un texto no se anima con keyframes
        self.assertFalse(easycap.animate_clip(p.clip(cid)))
        from pyedit.project import TClip
        c = TClip("v1", "image", 0, 0.0, "a.png", 0.0, 3.0, name="a.png")
        self.assertTrue(easycap.animate_clip(c, 0.2, True))
        self.assertAlmostEqual(motion.value_at(c, "scale", 0.0), motion.default_of("scale") * easycap.START)
        self.assertAlmostEqual(motion.value_at(c, "scale", 1.0), motion.default_of("scale"))
        self.assertAlmostEqual(motion.value_at(c, "opacity", 0.0), 0.0)
        self.assertAlmostEqual(motion.value_at(c, "opacity", 3.0 - easycap.OUT_TO), 0.0)
        self.assertTrue(easycap.animate_clip(c, 0.5, False))   # se puede volver a aplicar: reemplaza
        self.assertAlmostEqual(motion.value_at(c, "opacity", 2.99), 1.0)


class Silences(unittest.TestCase):
    LOG = ("[silencedetect @ 0x1] silence_start: 1.5\n[silencedetect @ 0x1] silence_end: 3.2 | silence_duration: 1.7\n"
           "[silencedetect @ 0x1] silence_start: 8.9\n")

    def test_parse_with_open_end(self):
        self.assertEqual(easycut.parse_silences(self.LOG, 10.0), [(1.5, 3.2), (8.9, 10.0)])

    def test_keep_segments_pads_merges_and_drops_short(self):
        keep = easycut.keep_segments([(1.5, 3.2), (8.9, 10.0)], 10.0)
        self.assertEqual(keep, [(0.0, 1.62), (3.08, 9.02)])
        self.assertEqual(easycut.keep_segments([(0.0, 10.0)], 10.0), [])
        self.assertEqual(easycut.keep_segments([(0.3, 0.5)], 10.0), [(0.0, 10.0)])      # se tocan: se unen
        self.assertEqual(easycut.keep_segments([(0.0, 4.0), (4.3, 10.0)], 10.0), [])     # 0.3 s: muy corto

    def test_parse_metadata(self):
        txt = "  Duration: 00:01:02.50, start: 0\n    creation_time   : 2025-03-04T10:00:00.000000Z\n"
        self.assertAlmostEqual(easycut.parse_duration(txt), 62.5)
        self.assertGreater(easycut.parse_created(txt), 0)
        self.assertEqual(easycut.parse_created("nada"), 0.0)

    def test_sort(self):
        ms = [easycut.Media("b.mp4", created=1.0), easycut.Media("a.mp4", created=2.0)]
        self.assertEqual([m.name for m in easycut.sort_media(ms, "date")], ["b.mp4", "a.mp4"])
        self.assertEqual([m.name for m in easycut.sort_media(ms, "name")], ["a.mp4", "b.mp4"])


class WithMedia(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.dir = d
        v = ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
        # 2 s de tono, 2 s de silencio, 2 s de tono
        tone = "sine=frequency=440:duration=6,volume='if(between(t,2,4),0,1)':eval=frame"
        ff("-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=6", "-f", "lavfi", "-i", tone,
           *v, "-c:a", "aac", "-metadata", "creation_time=2024-01-02T00:00:00Z", str(d / "b_habla.mp4"))
        ff("-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=3", *v,
           "-metadata", "creation_time=2024-01-01T00:00:00Z", str(d / "a_mudo.mp4"))
        ff("-f", "lavfi", "-i", "color=c=lime:s=64x64", "-frames:v", "1", str(d / "foto.png"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def paths(self):
        return [str(self.dir / n) for n in ("b_habla.mp4", "a_mudo.mp4", "foto.png")]

    def test_plan_finds_the_silence_and_orders_by_date(self):
        seen = []
        items = easycut.plan(self.paths(), "date", progress=lambda k, n, name: seen.append(k) or True)
        self.assertEqual([m.name for m in items][:2], ["a_mudo.mp4", "b_habla.mp4"])
        talk = next(m for m in items if m.name == "b_habla.mp4")
        self.assertEqual(len(talk.segments), 2, talk.silences)
        self.assertAlmostEqual(talk.segments[0][1], 2.12, delta=0.1)
        self.assertAlmostEqual(talk.segments[1][0], 3.88, delta=0.1)
        mute = next(m for m in items if m.name == "a_mudo.mp4")
        self.assertEqual(mute.segments, [(0.0, 3.0)])
        photo = next(m for m in items if m.name == "foto.png")
        self.assertEqual(photo.segments, [(0.0, 5.0)])
        self.assertIn("3 clips", easycut.summary(items))
        self.assertEqual(seen[-1], 3)

    def test_montage_places_pieces_with_zoom_and_dissolves_in_one_undo(self):
        c = Controller()
        c.auto_sequence = True
        items = easycut.plan(self.paths()[:2], "date")
        ids = c.build_montage(items, zoom="alt", transition=0.2)
        self.assertEqual(len(ids), 3)                              # mudo entero + 2 trozos con voz
        clips = sorted((c.project.clip(i) for i in ids), key=lambda x: x.start)
        for a, b in zip(clips, clips[1:]):
            self.assertAlmostEqual(a.end, b.start, places=3)        # sin huecos
        self.assertAlmostEqual(motion.base_value(clips[1], "scale"), motion.default_of("scale") * easycut.ZOOM_ALT)
        self.assertEqual(clips[1].trans_in.get("type"), "dissolve")
        self.assertEqual((c.project.width, c.project.height), (320, 180))
        c.undo()
        self.assertEqual(c.project.clips, [])

    def test_easycap_and_remove_on_the_controller(self):
        c = Controller()
        c.auto_sequence = True
        vid = [i for i in c.insert_media(self.paths()[1], 0, 0.0) if c.project.clip(i).kind == "video"][0]
        tid = c.project.add_text(0.0, 2.0, "Hola")
        done, skipped = c.apply_easycap(0.3, True, [vid, tid])
        self.assertEqual((done, skipped), (2, 0))
        self.assertEqual(c.project.clip(tid).anim["pop"], 0.3)
        self.assertTrue(motion.is_animated(c.project.clip(vid), "scale"))
        copy = Project.from_dict(c.project.to_dict())                # la animación se guarda con el proyecto
        self.assertEqual(copy.clip(tid).anim, c.project.clip(tid).anim)
        self.assertEqual(c.remove_easycap([vid, tid]), 2)
        self.assertEqual(c.project.clip(tid).anim, {})
        self.assertFalse(motion.is_animated(c.project.clip(vid), "scale"))
        c.undo()
        self.assertTrue(c.project.clip(tid).anim)

    def test_subtitles_with_pop(self):
        c = Controller()
        n = c.add_subtitles([(0.0, 1.0, "Uno"), (1.0, 2.0, "Dos")], anim=easycap.text_anim())
        self.assertEqual(n, 2)
        self.assertTrue(all(x.anim.get("type") == "pop" for x in c.project.clips if x.kind == "text"))

    @unittest.skipIf(default_font() is None, "sin fuente para dibujar texto")
    def test_text_pop_renders_growing_and_fading(self):
        p = Project()
        p.width, p.height = 320, 180
        cid = p.add_text(0.0, 2.0, "HOLA")
        p.set_props(cid, size=90, position="center", anim=easycap.text_anim(0.6, True))
        work = self.dir / "graph"
        work.mkdir(exist_ok=True)
        cmd = " ".join(build_render_command(p, str(self.dir / "x.mp4"), str(work))[0])
        graph = work / "graph.txt"                                  # el filtro puede ir en un archivo aparte
        if graph.exists():
            cmd += graph.read_text(encoding="utf-8")
        self.assertIn("fontsize='max(8,", cmd)
        self.assertIn("alpha='clip(", cmd)
        out = str(self.dir / "pop.mp4")
        render_project(p, out, **FAST)
        early, full, gone = bright_pixels(out, 0.1), bright_pixels(out, 1.0), bright_pixels(out, 1.98)
        self.assertGreater(full, 300)
        self.assertLess(early, full * 0.6)                          # al entrar: más pequeño y transparente
        self.assertLess(gone, full * 0.2)                           # fundido de salida


if __name__ == "__main__":
    unittest.main()
