import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from pyedit import transitions as tr  # noqa: E402
from pyedit.project import Project, TClip, build_render_command  # noqa: E402
from test_effects import make_color  # noqa: E402
import subprocess  # noqa: E402

W, H = 64, 36


def frame_color(path, t):
    from PIL import Image
    import io
    png = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{t}", "-i", path, "-frames:v", "1",
                          "-f", "image2pipe", "-c:v", "png", "-"], capture_output=True, check=True).stdout
    im = Image.open(io.BytesIO(png)).convert("RGB")
    return [im.getpixel((x, H // 2)) for x in (6, 32, 58)]


class ModelTest(unittest.TestCase):
    def proj(self):
        p = Project(width=W, height=H, fps=25)
        p.clips += [TClip(id="a", kind="video", track=0, start=0, path="a.mp4", src_in=0, src_out=2, src_len=5),
                    TClip(id="b", kind="video", track=0, start=2, path="b.mp4", src_in=0, src_out=2, src_len=5),
                    TClip(id="c", kind="video", track=0, start=5, path="c.mp4", src_in=0, src_out=2, src_len=5)]
        return p

    def test_set_and_clean(self):
        p = self.proj()
        self.assertTrue(p.set_transition("b", "in", "wipe_lr", 1.0))
        self.assertEqual(p.clip("b").trans_in, {"type": "wipe_lr", "dur": 1.0})
        self.assertTrue(p.set_transition("a", "out", "dissolve", 99))          # pegado a b → es la entrada de b
        self.assertEqual(p.clip("b").trans_in["type"], "dissolve")
        self.assertEqual(p.clip("b").trans_in["dur"], tr.MAX_DURATION)
        self.assertEqual(p.clip("a").trans_out, {})
        self.assertTrue(p.set_transition("b", "out", "dissolve", 1.0))         # c no está pegado → salida propia
        self.assertTrue(p.clip("b").trans_out)
        self.assertTrue(p.set_transition("b", "in", ""))
        self.assertEqual(p.clip("b").trans_in, {})
        with self.assertRaises(KeyError):
            p.set_transition("b", "in", "nope")
        p.clips.append(TClip(id="t", kind="text", track=1, start=0, src_out=1))
        self.assertFalse(p.set_transition("t", "in", "dissolve"))

    def test_plan_cut_and_lone(self):
        p = self.proj()
        p.set_transition("b", "in", "dissolve", 1.0)
        pl = tr.plan(p.clips)
        self.assertAlmostEqual(pl["b"].pre, 0.5)
        self.assertAlmostEqual(pl["a"].post, 0.5)
        self.assertEqual(pl["b"].tin, ("dissolve", 1.0))
        p.set_transition("c", "in", "slide_lr", 1.0)                           # hueco con b → entra sola
        pl = tr.plan(p.clips)
        self.assertEqual((pl["c"].pre, pl["c"].tin), (0.0, ("slide_lr", 1.0)))
        p.set_transition("b", "in", "dip", 1.0)
        pl = tr.plan(p.clips)
        self.assertEqual(pl["a"].tout, ("dissolve", 0.5))
        self.assertEqual((pl["a"].post, pl["b"].pre), (0.0, 0.0))

    def test_split_moves_transitions_to_the_right_halves_and_save_roundtrip(self):
        p = self.proj()
        p.set_transition("b", "in", "wipe_rl", 1.0)
        p.set_transition("b", "out", "dissolve", 0.5)
        p.split(3.0)
        halves = sorted([c for c in p.clips if c.start in (2, 3)], key=lambda c: c.start)
        self.assertTrue(halves[0].trans_in and not halves[0].trans_out)
        self.assertTrue(halves[1].trans_out and not halves[1].trans_in)
        q = Project.from_dict(p.to_dict())
        self.assertEqual(q.clip(halves[0].id).trans_in, halves[0].trans_in)


class RenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.d = cls._tmp.name
        cls.red = os.path.join(cls.d, "r.mp4")
        cls.blue = os.path.join(cls.d, "b.mp4")
        make_color(cls.red, "0xff0000", w=W, h=H, seconds=2.0)
        make_color(cls.blue, "0x0000ff", w=W, h=H, seconds=2.0)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def render(self, p, name):
        out = os.path.join(self.d, name)
        cmd, _ = build_render_command(p, out, self.d)
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stdout[-600:] + r.stderr[-1200:])
        return out

    def proj(self, kind, dur=1.0):
        p = Project(width=W, height=H, fps=25)
        p.clips += [TClip(id="a", kind="video", track=0, start=0, path=self.red, src_in=0, src_out=2, src_len=2),
                    TClip(id="b", kind="video", track=0, start=2, path=self.blue, src_in=0, src_out=2, src_len=2)]
        p.set_transition("b", "in", kind, dur)
        return p

    def test_no_transition_is_a_hard_cut(self):
        out = self.render(self.proj("", 1.0), "cut.mp4")
        self.assertGreater(frame_color(out, 1.9)[1][0], 200)
        self.assertGreater(frame_color(out, 2.1)[1][2], 200)

    def test_dissolve_blends_around_the_cut(self):
        out = self.render(self.proj("dissolve", 1.0), "dis.mp4")
        before, mid, after = frame_color(out, 1.3)[1], frame_color(out, 2.0)[1], frame_color(out, 2.7)[1]
        self.assertGreater(before[0], 240)                                      # antes de empezar la transición: solo rojo
        self.assertTrue(60 < mid[0] < 200 and 60 < mid[2] < 200, mid)           # en el corte: mezcla de los dos
        self.assertGreater(after[2], 240)
        self.assertEqual(self.render_duration(out), 4.0)

    def render_duration(self, path):
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True).stdout
        return round(float(r), 1)

    def test_wipe_reveals_from_the_left(self):
        out = self.render(self.proj("wipe_lr", 1.0), "wipe.mp4")
        left, centre, right = frame_color(out, 2.0)
        self.assertGreater(left[2], 200)                                         # a mitad del barrido la izquierda ya es azul
        self.assertGreater(right[0], 200)                                        # y la derecha sigue roja
        self.assertGreater(frame_color(out, 2.7)[2][2], 200)

    def test_slide_moves_new_clip_in(self):
        out = self.render(self.proj("slide_lr", 1.0), "slide.mp4")
        left, centre, right = frame_color(out, 2.0)
        self.assertGreater(left[2], 200)                                         # entra por la izquierda: ahí ya hay azul
        self.assertGreater(right[0], 200)                                        # y a la derecha aún se ve el rojo
        self.assertGreater(frame_color(out, 2.8)[0][2], 200)

    def test_dip_and_lone_fade_in(self):
        out = self.render(self.proj("dip", 1.0), "dip.mp4")
        mid = frame_color(out, 2.0)[1]
        self.assertLess(max(mid), 60, mid)                                       # a negro en el corte
        p = self.proj("dissolve", 1.0)
        p.clip("b").start = 3.0                                                  # con hueco: entra sola sobre el negro
        out = self.render(p, "lone.mp4")
        self.assertLess(max(frame_color(out, 3.05)[1]), 60)
        self.assertGreater(frame_color(out, 4.2)[1][2], 240)

    def raw(self, p, in_out, stream="video"):
        cmd, _ = build_render_command(p, "pipe:1", self.d, in_out=in_out, stream=stream)
        r = subprocess.run(cmd, capture_output=True, cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stderr[-1200:])
        import numpy as np
        if stream == "audio":
            return np.frombuffer(r.stdout, np.int16).reshape(-1, 2).astype(int)
        return np.frombuffer(r.stdout, np.uint8).reshape(-1, H, W, 3).astype(int)

    def test_a_range_that_starts_or_ends_inside_a_transition_looks_like_the_whole(self):
        # el visor en pausa, la reproducción por trozos y exportar entre entrada y salida dibujan solo un tramo:
        # si su borde cae dentro de la transición, no puede acortarla ni quitarla
        lone = self.proj("dissolve", 1.0)
        lone.clip("b").start = 3.0
        cases = [(self.proj(k, 1.0), (1.6, 1.88, 2.12, 2.4)) for k in ("dissolve", "dip", "wipe_lr")]
        cases.append((lone, (3.2, 3.6)))
        for p, starts in cases:
            full = self.raw(p, None)
            for a in starts:
                part = self.raw(p, (a, a + 0.2))
                n = int(round(a * 25))
                self.assertEqual(len(part), 5)
                self.assertLess(abs(part - full[n:n + 5]).mean(), 2.0, (p.clip("b").trans_in, a))
            head = self.raw(p, (0.0, starts[1]))                             # termina dentro de la transición
            self.assertLess(abs(head - full[:len(head)]).mean(), 2.0, (p.clip("b").trans_in, "fin"))
        self.assertEqual(tr.safe_range(lone.clips, 1.0, 1.5, 25), (1.0, 1.5))   # lejos de transiciones: igual

    def test_the_sound_of_a_range_inside_a_transition_stays_in_place(self):
        noise = os.path.join(self.d, "ruido.wav")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anoisesrc=d=4:seed=7:a=0.5",
                        "-ac", "2", "-ar", "48000", noise], check=True)
        p = self.proj("dissolve", 1.0)
        p.clips.append(TClip(id="s", kind="audio", track=3, start=0, path=noise, src_in=0, src_out=4, src_len=4))
        full = self.raw(p, None, "audio")
        part = self.raw(p, (2.3, 2.8), "audio")
        start = round(2.3 * 48000)
        self.assertEqual(len(part), int(0.5 * 48000))
        self.assertLess(abs(part - full[start:start + len(part)]).mean(), 50)   # mismo sonido en el mismo instante

    def test_transition_with_effects_and_motion(self):
        p = self.proj("wipe_tb", 1.0)
        p.fx_edit("b", "add", type="invert")
        p.clip("b").motion = {"scale": {"v": 50.0, "k": []}}
        out = self.render(p, "mix.mp4")
        self.assertTrue(os.path.getsize(out) > 0)


if __name__ == "__main__":
    unittest.main()
