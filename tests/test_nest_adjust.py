"""Capa de ajuste y secuencias anidadas, de extremo a extremo con FFmpeg (exportación real) y en el modelo:
anidar sin renderizar, la imagen y el sonido iguales que sin anidar, desanidar a las pistas originales sin pisar nada."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import EditorError, probe, render_project  # noqa: E402
from pyedit.kinds import ADJUST, NEST, NEST_AUDIO  # noqa: E402
from pyedit.project import Project, TClip, new_id  # noqa: E402
from tests.test_engine import loudness, pixel  # noqa: E402


def make(path, *args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args, str(path)], check=True)


def crop_pixel(video, t, x, y, size=8):
    """Color promedio de un cuadrito de `size` px en (x, y) del fotograma del segundo t."""
    out = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-ss", f"{t}", "-i", video, "-frames:v", "1",
         "-vf", f"crop={size}:{size}:{x}:{y},scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True).stdout
    return tuple(out[:3])


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.d = d
        v = ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
        make(d / "red.mp4", "-f", "lavfi", "-i", "color=c=red:s=320x180:r=25", "-f", "lavfi",
             "-i", "sine=frequency=440", "-t", "3", *v, "-c:a", "aac")
        make(d / "blue.mp4", "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=25", "-t", "3", *v)
        make(d / "green.mp4", "-f", "lavfi", "-i", "color=c=0x00ff00:s=320x180:r=25", "-t", "3", *v)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def project(self):
        return Project(width=320, height=180, fps=25.0)

    def video(self, p, name, track, start=0.0, length=3.0):
        c = TClip(id=new_id(), kind="video", track=track, start=start, path=str(self.d / name),
                  src_in=0.0, src_out=length, src_len=3.0)
        p.clips.append(c)
        return c

    def audio(self, p, name, track, start=0.0, length=3.0):
        c = TClip(id=new_id(), kind="audio", track=track, start=start, path=str(self.d / name),
                  src_in=0.0, src_out=length, src_len=3.0)
        p.clips.append(c)
        return c

    def render(self, p, name):
        return render_project(p, str(self.d / name))


class AdjustmentLayer(Base):
    def adjust(self, p, track, start, length):
        c = TClip(id=new_id(), kind=ADJUST, track=track, start=start, src_out=length, name="Capa de ajuste")
        p.clips.append(c)
        return c

    def test_effects_reach_everything_below_only_in_its_span(self):
        p = self.project()
        self.video(p, "red.mp4", 0)
        adj = self.adjust(p, 1, 1.0, 1.0)
        p.fx_edit(adj.id, "add", type="invert")                     # rojo invertido = cian
        out = self.render(p, "adj.mp4")
        r0, r1, r2 = pixel(out, 0.5), pixel(out, 1.5), pixel(out, 2.5)
        self.assertGreater(r0[0], 200)
        self.assertLess(r1[0], 60)
        self.assertGreater(r1[1], 200)
        self.assertGreater(r1[2], 200)
        self.assertGreater(r2[0], 200)

    def test_tracks_above_are_not_touched_and_opacity_mixes(self):
        p = self.project()
        self.video(p, "red.mp4", 0)
        adj = self.adjust(p, 1, 0.0, 3.0)
        p.fx_edit(adj.id, "add", type="invert")
        top = self.video(p, "blue.mp4", 2)                          # V3 encima: no se invierte
        p.motion_edit(top.id, "set", "scale", value=50.0)
        out = self.render(p, "adj_top.mp4")
        center = crop_pixel(out, 1.0, 156, 86)
        corner = crop_pixel(out, 1.0, 4, 4)
        self.assertGreater(center[2], 200)                          # el azul de arriba sigue azul
        self.assertLess(center[0], 60)
        self.assertLess(corner[0], 60)                              # lo de abajo, invertido
        p.set_props(adj.id, opacity=0.5)
        half = crop_pixel(self.render(p, "adj_half.mp4"), 1.0, 4, 4)
        self.assertTrue(90 < half[0] < 170, half)                   # mitad rojo, mitad cian

    def test_without_effects_it_changes_nothing(self):
        p = self.project()
        self.video(p, "red.mp4", 0)
        self.adjust(p, 1, 0.0, 3.0)
        self.assertGreater(pixel(self.render(p, "adj_empty.mp4"), 1.0)[0], 200)


class Nesting(Base):
    def edit(self):
        p = self.project()
        self.video(p, "red.mp4", 0)                                 # V1 rojo con su audio en A1
        self.audio(p, "red.mp4", 3)
        blue = self.video(p, "blue.mp4", 1, start=1.0, length=1.5)   # V2 azul a media escala
        p.motion_edit(blue.id, "set", "scale", value=50.0)
        return p, blue

    def test_nest_keeps_picture_and_sound_identical(self):
        p, blue = self.edit()
        before = self.render(p, "plain.mp4")
        ids = p.nest_clips([c.id for c in p.clips], "Escena 1")
        kinds = sorted(p.clip(i).kind for i in ids)
        self.assertEqual(kinds, [NEST, NEST_AUDIO])
        self.assertEqual(len(p.clips), 2)
        self.assertEqual(len(p.sequences), 1)
        after = self.render(p, "nested.mp4")
        for t, x, y in ((0.5, 4, 4), (1.5, 4, 4), (1.5, 156, 86)):
            a, b = crop_pixel(before, t, x, y), crop_pixel(after, t, x, y)
            for ca, cb in zip(a, b):
                self.assertLess(abs(ca - cb), 12, (t, x, y, a, b))
        self.assertGreater(loudness(after, 0.3, 1.0), -30)
        self.assertAlmostEqual(probe(after).duration, 3.0, delta=0.15)

    def test_nest_is_transparent_and_its_effects_apply_to_the_whole(self):
        p = self.project()
        self.video(p, "green.mp4", 0)                                # V1 verde fuera del anidado
        blue = self.video(p, "blue.mp4", 1)
        p.motion_edit(blue.id, "set", "scale", value=50.0)
        nest = p.clip(p.nest_clips([blue.id])[0])
        out = self.render(p, "nest_alpha.mp4")
        self.assertGreater(crop_pixel(out, 1.0, 4, 4)[1], 200)        # alrededor del azul se ve el verde de abajo
        self.assertGreater(crop_pixel(out, 1.0, 156, 86)[2], 200)
        p.fx_edit(nest.id, "add", type="invert")                     # azul invertido = amarillo
        inv = crop_pixel(self.render(p, "nest_fx.mp4"), 1.0, 156, 86)
        self.assertGreater(inv[0], 200)
        self.assertGreater(inv[1], 200)
        self.assertLess(inv[2], 60)

    def test_trim_and_text_box_inside_a_nest(self):
        p = self.project()
        self.video(p, "red.mp4", 0)
        text = TClip(id=new_id(), kind="text", track=1, start=0.0, src_out=3.0, text="HOLA", size=40, box=True)
        p.clips.append(text)
        nest = p.clip(p.nest_clips([text.id])[0])
        nest.src_in, nest.src_out = 1.0, 2.0                         # recortado: solo un segundo
        nest.start = 1.0
        out = self.render(p, "nest_text.mp4")
        self.assertGreater(pixel(out, 0.5)[0], 200)
        self.assertLess(crop_pixel(out, 1.5, 150, 88, 4)[0], 235)    # el texto o su fondo se ven en el centro
        self.assertGreater(crop_pixel(out, 2.5, 150, 88, 4)[0], 200)  # ya no

    def test_unnest_puts_everything_back_where_it_was(self):
        p, blue = self.edit()
        before = {(c.kind, c.track, round(c.start, 3), round(c.end, 3)) for c in p.clips}
        nest = p.nest_clips([c.id for c in p.clips])[0]
        back = p.unnest(nest)
        self.assertEqual(len(back), 3)
        after = {(c.kind, c.track, round(c.start, 3), round(c.end, 3)) for c in p.clips}
        self.assertEqual(before, after)
        self.assertEqual(p.prune_sequences(), 1)
        self.assertEqual(p.sequences, {})

    def test_unnest_never_overwrites_other_clips(self):
        p = self.project()
        self.video(p, "red.mp4", 0, 0.0, 2.0)
        red_id = p.clips[-1].id
        nest = p.clip(p.nest_clips([red_id])[0])
        nest.start = 5.0                                             # el anidado se movió
        self.video(p, "blue.mp4", 0, 5.0, 2.0)                       # y algo nuevo ocupa su pista original
        p.clips[-1].track = 0
        nest.track = 1
        back = p.clip(p.unnest(nest.id)[0])
        self.assertNotEqual(back.track, 0)
        self.assertEqual(sum(1 for c in p.clips if c.track == 0), 1)

    def test_nest_never_overwrites_unselected_clips(self):
        p = self.project()
        a = self.video(p, "red.mp4", 0, 0.0, 1.0)
        self.video(p, "blue.mp4", 0, 1.0, 1.0)                      # no se anida, en la misma pista
        b = self.video(p, "green.mp4", 1, 0.0, 2.0)
        nest = p.clip(p.nest_clips([a.id, b.id])[0])
        self.assertEqual(len([c for c in p.clips if c.kind == "video"]), 1)
        self.assertNotEqual(nest.track, 0)

    def test_a_nest_cannot_contain_itself(self):
        p = self.project()
        red = self.video(p, "red.mp4", 0)
        nest = p.clip(p.nest_clips([red.id])[0])
        p.sequences[nest.nest]["clips"].append(
            {"id": "x", "kind": NEST, "track": 0, "start": 0.0, "src_out": 1.0, "nest": nest.nest})
        with self.assertRaises(EditorError):
            self.render(p, "loop.mp4")

    def test_saved_project_keeps_its_nests(self):
        p, _ = self.edit()
        p.nest_clips([c.id for c in p.clips], "Escena")
        path = str(self.d / "nest.ccsp")
        p.save(path)
        q = Project.load(path)
        self.assertEqual(q.sequences.keys(), p.sequences.keys())
        self.assertEqual(q.sequence(next(iter(q.sequences))).name, "Escena")


if __name__ == "__main__":
    unittest.main()
