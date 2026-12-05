"""
Pruebas del motor multipista (sin Qt). Necesitan FFmpeg instalado.

    python -m unittest tests.test_engine -v
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import EditorError, Project, RenderCancelled, probe, render_project  # noqa: E402

FAST = dict(preset="ultrafast", crf=30)


def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def pixel(video, t):
    """Color promedio (R, G, B) del fotograma en el segundo t."""
    out = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-ss", f"{t}", "-i", video, "-frames:v", "1",
         "-vf", "scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True).stdout
    return tuple(out[:3])


def loudness(video, t0, dur):
    """max_volume (dB) del tramo de audio; muy negativo = silencio."""
    res = subprocess.run(
        ["ffmpeg", "-hide_banner", "-ss", f"{t0}", "-t", f"{dur}", "-i", video, "-vn",
         "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True)
    m = re.search(r"max_volume: (-?[\d.]+|-inf) dB", res.stderr)
    return float(m.group(1)) if m and m.group(1) != "-inf" else -99.0


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.dir = d
        v = ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
        # A: 6 s con audio 440 Hz | B: 6 s con audio 660 Hz | C: 4 s sin audio
        ff("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-f", "lavfi", "-i", "sine=frequency=440",
           "-t", "6", *v, "-c:a", "aac", str(d / "a.mp4"))
        ff("-f", "lavfi", "-i", "smptebars=size=640x360:rate=30", "-f", "lavfi", "-i", "sine=frequency=660",
           "-t", "6", *v, "-c:a", "aac", str(d / "b.mp4"))
        ff("-f", "lavfi", "-i", "testsrc=size=320x240:rate=25", "-t", "4", *v, str(d / "c.mp4"))
        # colores sólidos para verificar capas y tiempos
        ff("-f", "lavfi", "-i", "color=c=red:s=640x360:r=30", "-t", "4", *v, str(d / "red.mp4"))
        ff("-f", "lavfi", "-i", "color=c=blue:s=640x360:r=30", "-t", "2", *v, str(d / "blue.mp4"))
        ff("-f", "lavfi", "-i", "color=c=lime:s=200x200", "-frames:v", "1", str(d / "img.png"))
        ff("-f", "lavfi", "-i", "sine=frequency=880", "-t", "4", str(d / "tono.mp3"))
        cls.p = {n: str(d / n) for n in ("a.mp4", "b.mp4", "c.mp4", "red.mp4", "blue.mp4", "img.png", "tono.mp3")}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def new(self):
        proj = Project(width=640, height=360, fps=30)
        return proj

    def put(self, proj, name, track, start, **kw):
        info = None if name.endswith(".png") else probe(self.p[name])
        return proj.insert_media(self.p[name], info, track, start, **kw)

    # ---------- edición ----------

    def test_insert_creates_linked_pair(self):
        proj = self.new()
        ids = self.put(proj, "a.mp4", 0, 1.0)
        self.assertEqual(len(ids), 2)
        v, a = proj.clip(ids[0]), proj.clip(ids[1])
        self.assertEqual((v.kind, v.track), ("video", 0))
        self.assertEqual((a.kind, a.track), ("audio", 3))
        self.assertEqual(v.link, a.link)
        self.assertTrue(v.link)
        self.assertAlmostEqual(proj.duration, 7.0, places=1)

    def test_video_without_audio_has_single_clip(self):
        proj = self.new()
        self.assertEqual(len(self.put(proj, "c.mp4", 0, 0)), 1)

    def test_overwrite_splits_underlying_clip(self):
        proj = self.new()
        self.put(proj, "a.mp4", 0, 0)                      # [0, 6)
        self.put(proj, "b.mp4", 0, 2, src_in=0, src_out=2)  # sobrescribe [2, 4)
        vids = proj.clips_on(0)
        self.assertEqual([round(c.start, 2) for c in vids], [0.0, 2.0, 4.0])
        self.assertEqual([c.path.endswith("a.mp4") for c in vids], [True, False, True])
        right = vids[2]
        self.assertAlmostEqual(right.src_in, 4.0, places=2)
        self.assertAlmostEqual(right.duration, 2.0, places=2)

    def test_split_keeps_pair_linked(self):
        proj = self.new()
        ids = self.put(proj, "a.mp4", 0, 0)
        rights = proj.split(3.0, [ids[0]])
        self.assertEqual(len(rights), 2)                   # video y audio
        r_v, r_a = proj.clip(rights[0]), proj.clip(rights[1])
        self.assertEqual(r_v.link, r_a.link)
        self.assertNotEqual(r_v.link, proj.clip(ids[0]).link)
        self.assertAlmostEqual(proj.clip(ids[0]).duration, 3.0, places=2)
        self.assertAlmostEqual(r_v.start, 3.0, places=2)
        self.assertAlmostEqual(r_v.src_in, 3.0, places=2)

    def test_move_group_and_clamp_at_zero(self):
        proj = self.new()
        ids = self.put(proj, "a.mp4", 0, 2.0)
        dt, _ = proj.move([ids[0]], -5.0)                  # no puede pasar de 0
        self.assertAlmostEqual(dt, -2.0, places=3)
        self.assertAlmostEqual(proj.clip(ids[0]).start, 0.0, places=3)
        self.assertAlmostEqual(proj.clip(ids[1]).start, 0.0, places=3)   # el audio enlazado también

    def test_move_vertical_only_moves_same_class(self):
        proj = self.new()
        ids = self.put(proj, "a.mp4", 0, 0)
        _, dtrack = proj.move([ids[0]], 0.0, dtrack=1, primary=ids[0])
        self.assertEqual(dtrack, 1)
        self.assertEqual(proj.clip(ids[0]).track, 1)       # video subió a V2
        self.assertEqual(proj.clip(ids[1]).track, 3)       # audio se quedó en A1
        _, dtrack = proj.move([ids[0]], 0.0, dtrack=99, primary=ids[0])
        self.assertEqual(proj.clip(ids[0]).track, 2)       # tope: V3

    def test_move_overwrites_target(self):
        proj = self.new()
        a = self.put(proj, "red.mp4", 0, 0)                # [0, 4)
        b = self.put(proj, "blue.mp4", 0, 4)               # [4, 6)
        proj.move([b[0]], -3.0)                            # blue a [1, 3): parte a red
        starts = [round(c.start, 2) for c in proj.clips_on(0)]
        self.assertEqual(starts, [0.0, 1.0, 3.0])

    def test_trim_respects_source_and_neighbors(self):
        proj = self.new()
        ids = self.put(proj, "a.mp4", 0, 0, src_in=0, src_out=3)      # [0, 3), sin vecinos
        d = proj.trim(ids[0], "end", 10.0)                             # límite: el archivo dura 6
        self.assertAlmostEqual(d, 3.0, places=2)
        self.assertAlmostEqual(proj.clip(ids[0]).end, 6.0, places=2)
        # con vecino en 4 manda el vecino, no el archivo
        proj2 = self.new()
        i2 = self.put(proj2, "a.mp4", 0, 0, src_in=0, src_out=3)
        self.put(proj2, "b.mp4", 0, 4)
        d2 = proj2.trim(i2[0], "end", 10.0)
        self.assertAlmostEqual(d2, 1.0, places=2)
        # recortar el inicio hacia dentro mueve start y src_in
        d3 = proj2.trim(i2[0], "start", 1.0)
        self.assertAlmostEqual(d3, 1.0, places=2)
        c = proj2.clip(i2[0])
        self.assertAlmostEqual(c.start, 1.0, places=2)
        self.assertAlmostEqual(c.src_in, 1.0, places=2)

    def test_delete_ripple_closes_gap(self):
        proj = self.new()
        a = self.put(proj, "red.mp4", 0, 0)                # [0, 4)
        b = self.put(proj, "blue.mp4", 0, 4)               # [4, 6)
        proj.delete([a[0]], ripple=True)
        self.assertAlmostEqual(proj.clip(b[0]).start, 0.0, places=3)
        proj2 = self.new()
        a2 = self.put(proj2, "red.mp4", 0, 0)
        b2 = self.put(proj2, "blue.mp4", 0, 4)
        proj2.delete([a2[0]], ripple=False)
        self.assertAlmostEqual(proj2.clip(b2[0]).start, 4.0, places=3)

    def test_set_speed_updates_linked_pair(self):
        proj = self.new()
        ids = self.put(proj, "a.mp4", 0, 0)
        proj.set_props(ids[0], speed=2.0)
        self.assertAlmostEqual(proj.clip(ids[0]).duration, 3.0, places=2)
        self.assertAlmostEqual(proj.clip(ids[1]).duration, 3.0, places=2)

    def test_serialization_roundtrip(self):
        proj = self.new()
        self.put(proj, "a.mp4", 0, 1.5)
        proj.add_text(1.0, 2.0, "Hola")
        proj.media.append(self.p["a.mp4"])
        proj.seq_in, proj.seq_out = 1.0, 2.5
        copy = Project.from_dict(proj.to_dict())
        self.assertEqual(proj.to_dict(), copy.to_dict())
        f = self.dir / "p.pproj"
        proj.save(str(f))
        self.assertEqual(Project.load(str(f)).to_dict(), proj.to_dict())

    # ---------- render ----------

    def test_render_layers_timing_and_gaps(self):
        proj = self.new()
        self.put(proj, "red.mp4", 0, 0)                    # V1 rojo [0, 4)
        self.put(proj, "blue.mp4", 1, 1.0)                 # V2 azul [1, 3) encima
        out = str(self.dir / "layers.mp4")
        render_project(proj, out, **FAST)
        info = probe(out)
        self.assertAlmostEqual(info.duration, 4.0, delta=0.15)
        self.assertEqual((info.width, info.height), (640, 360))
        r0, g0, b0 = pixel(out, 0.5)
        r1, g1, b1 = pixel(out, 2.0)
        r2, g2, b2 = pixel(out, 3.5)
        self.assertGreater(r0, 180); self.assertLess(b0, 80)       # rojo
        self.assertGreater(b1, 180); self.assertLess(r1, 80)       # azul encima
        self.assertGreater(r2, 180); self.assertLess(b2, 80)       # vuelve el rojo

    def test_render_gap_is_black(self):
        proj = self.new()
        self.put(proj, "red.mp4", 0, 0, src_in=0, src_out=1)      # [0, 1)
        self.put(proj, "red.mp4", 0, 2, src_in=0, src_out=1)      # [2, 3)
        out = str(self.dir / "gap.mp4")
        render_project(proj, out, **FAST)
        self.assertAlmostEqual(probe(out).duration, 3.0, delta=0.15)
        r, g, b = pixel(out, 1.5)
        self.assertLess(max(r, g, b), 40)                         # negro en el hueco
        self.assertGreater(pixel(out, 0.5)[0], 180)

    def test_render_opacity_and_fade(self):
        proj = self.new()
        ids = self.put(proj, "red.mp4", 0, 0, src_in=0, src_out=2)
        proj.set_props(ids[0], opacity=0.5)
        out = str(self.dir / "opacity.mp4")
        render_project(proj, out, **FAST)
        r, g, b = pixel(out, 1.0)
        self.assertTrue(90 < r < 170, f"R={r}")                   # rojo al 50% sobre negro
        proj2 = self.new()
        i2 = self.put(proj2, "red.mp4", 0, 0, src_in=0, src_out=2)
        proj2.set_props(i2[0], fade_in=1.0)
        out2 = str(self.dir / "fade.mp4")
        render_project(proj2, out2, **FAST)
        self.assertLess(pixel(out2, 0.1)[0], 60)                  # casi negro al empezar
        self.assertGreater(pixel(out2, 1.5)[0], 180)              # rojo pleno después

    def test_render_audio_positions_and_volume(self):
        proj = self.new()
        self.put(proj, "red.mp4", 0, 0)                           # video mudo de fondo, 4 s
        info = probe(self.p["tono.mp3"])
        ids = proj.insert_media(self.p["tono.mp3"], info, 3, 2.0, src_in=0, src_out=2)  # A1 [2, 4)
        out = str(self.dir / "audio.mp4")
        render_project(proj, out, **FAST)
        self.assertLess(loudness(out, 0.2, 1.0), -50)             # silencio antes de 2 s
        loud = loudness(out, 2.3, 1.2)
        self.assertGreater(loud, -25)                              # se oye el tono (mono->estéreo baja ~3 dB)
        proj.set_props(ids[0], volume=0.25)
        out2 = str(self.dir / "audio_low.mp4")
        render_project(proj, out2, **FAST)
        self.assertLess(loudness(out2, 2.3, 1.2), loud - 8)       # bajó ~12 dB

    def test_render_disabled_track_is_skipped(self):
        proj = self.new()
        self.put(proj, "red.mp4", 0, 0, src_in=0, src_out=2)
        self.put(proj, "blue.mp4", 1, 0)
        proj.tracks[1].enabled = False                            # V2 oculta
        out = str(self.dir / "hidden.mp4")
        render_project(proj, out, **FAST)
        self.assertGreater(pixel(out, 1.0)[0], 180)               # solo se ve el rojo

    def test_render_image_text_and_speed(self):
        proj = self.new()
        self.put(proj, "img.png", 0, 0)                           # imagen verde 5 s
        proj.add_text(1.0, 2.0, "Hola Mundo")
        self.put(proj, "c.mp4", 0, 5, src_in=0, src_out=2)
        ids = self.put(proj, "a.mp4", 0, 7, src_in=0, src_out=4)
        proj.set_props(ids[0], speed=2.0)                         # 2 s
        out = str(self.dir / "mix.mp4")
        render_project(proj, out, **FAST)
        info = probe(out)
        self.assertAlmostEqual(info.duration, 9.0, delta=0.2)
        self.assertTrue(info.has_audio)
        self.assertGreater(pixel(out, 0.5)[1], 150)               # verde de la imagen
        self.assertNotEqual(pixel(out, 0.5), pixel(out, 1.8))     # el texto cambia el cuadro

    def test_render_range_and_progress(self):
        proj = self.new()
        self.put(proj, "a.mp4", 0, 0)
        out = str(self.dir / "range.mp4")
        seen = []
        render_project(proj, out, on_progress=seen.append, in_out=(1.0, 3.0), **FAST)
        self.assertAlmostEqual(probe(out).duration, 2.0, delta=0.15)
        self.assertTrue(seen and seen[-1] == 1.0)

    def test_render_cancel(self):
        proj = self.new()
        self.put(proj, "a.mp4", 0, 0)
        out = str(self.dir / "cancel.mp4")
        with self.assertRaises(RenderCancelled):
            render_project(proj, out, should_cancel=lambda: True, **FAST)
        self.assertFalse(os.path.exists(out))

    def test_errors_are_readable(self):
        with self.assertRaises(EditorError):
            render_project(Project(), str(self.dir / "empty.mp4"))
        proj = self.new()
        self.put(proj, "red.mp4", 0, 0)
        proj.clips[0].path = str(self.dir / "no_existe.mp4")
        with self.assertRaises(EditorError) as ctx:
            render_project(proj, str(self.dir / "x.mp4"))
        self.assertIn("no_existe.mp4", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
