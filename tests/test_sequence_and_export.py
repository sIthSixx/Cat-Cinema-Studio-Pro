"""La secuencia adopta el formato del primer video + exportación real de extremo a extremo (necesita FFmpeg)."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import export_logic as ex  # noqa: E402
from editor.controller import Controller  # noqa: E402
from pyedit import hardware as hw, probe, render_project  # noqa: E402
from tests.test_engine import loudness, pixel  # noqa: E402


def make(path, *args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args, str(path)], check=True)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.d = d
        v = ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
        make(d / "hd25.mp4", "-f", "lavfi", "-i", "color=c=red:s=1280x720:r=25", "-f", "lavfi", "-i", "sine=frequency=440",
             "-t", "3", *v, "-c:a", "aac")
        make(d / "ntsc.mp4", "-f", "lavfi", "-i", "color=c=green:s=640x360:r=30000/1001", "-t", "2", *v)
        make(d / "odd.mp4", "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=24", "-t", "2", *v)
        make(d / "blue.mp4", "-f", "lavfi", "-i", "color=c=blue:s=640x360:r=30", "-t", "2", *v)
        make(d / "tono.wav", "-f", "lavfi", "-i", "sine=frequency=880", "-t", "4")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def ctl(self):
        c = Controller()
        c.auto_sequence = True
        return c

    def p(self, name):
        return str(self.d / name)


class AdoptSequenceTests(Base):
    def test_first_video_sets_resolution_and_fps(self):
        c = self.ctl()
        c.insert_media(self.p("hd25.mp4"), 0, 0.0)
        self.assertEqual((c.project.width, c.project.height, c.project.fps), (1280, 720, 25.0))

    def test_creating_the_sequence_from_the_first_clip_is_one_undo_step(self):
        c = self.ctl()
        c.insert_media(self.p("hd25.mp4"), 0, 0.0)
        c.undo()
        self.assertEqual((c.project.width, c.project.height, c.project.fps), (1920, 1080, 30.0))
        self.assertEqual(len(c.project.clips), 0)
        c.redo()
        self.assertEqual((c.project.width, c.project.height, c.project.fps), (1280, 720, 25.0))

    def test_match_sequence_to_a_media_even_with_clips(self):
        c = self.ctl()
        c.insert_media(self.p("hd25.mp4"), 0, 0.0)
        self.assertEqual(c.match_sequence_to(self.p("ntsc.mp4"))[:2], (640, 360))
        self.assertAlmostEqual(c.project.fps, 30000 / 1001, places=6)
        c.undo()
        self.assertEqual((c.project.width, c.project.height, c.project.fps), (1280, 720, 25.0))
        from pyedit import EditorError
        with self.assertRaises(EditorError):
            c.match_sequence_to(self.p("tono.wav"))

    def test_ntsc_rate_is_exact(self):
        c = self.ctl()
        c.insert_media(self.p("ntsc.mp4"), 0, 0.0)
        self.assertAlmostEqual(c.project.fps, 30000 / 1001, places=6)

    def test_only_the_first_clip_decides(self):
        c = self.ctl()
        c.insert_media(self.p("hd25.mp4"), 0, 0.0)
        c.insert_media(self.p("odd.mp4"), 0, 5.0)
        self.assertEqual((c.project.width, c.project.height), (1280, 720))

    def test_audio_only_does_not_change_the_sequence(self):
        c = self.ctl()
        c.insert_media(self.p("tono.wav"), 3, 0.0)
        self.assertEqual((c.project.width, c.project.height, c.project.fps), (1920, 1080, 30.0))
        c.insert_media(self.p("hd25.mp4"), 0, 0.0)               # ya hay clips: el video tampoco la cambia
        self.assertEqual((c.project.width, c.project.height), (1920, 1080))

    def test_locked_size_and_disabled_option_are_respected(self):
        c = self.ctl()
        c.size_locked = True
        c.insert_media(self.p("hd25.mp4"), 0, 0.0)
        self.assertEqual((c.project.width, c.project.height), (1920, 1080))
        c2 = Controller()                                        # sin auto_sequence (el comportamiento clásico)
        c2.insert_media(self.p("hd25.mp4"), 0, 0.0)
        self.assertEqual((c2.project.width, c2.project.height), (1920, 1080))

    def test_new_project_unlocks_and_undo_keeps_consistency(self):
        c = self.ctl()
        c.size_locked = True
        c.new_project(1920, 1080, 30.0)
        self.assertFalse(c.size_locked)
        c.insert_media(self.p("hd25.mp4"), 0, 0.0)
        self.assertEqual(c.project.fps, 25.0)


class ExportIntegrationTests(Base):
    def render(self, c, name="out.mp4", profile=None, mode="auto", **extra):
        out = str(self.d / name)
        opts = ex.render_options("Borrador rápido (mitad de resolución)", profile, mode)
        opts.update(extra)
        render_project(c.project, out, **opts)
        return out

    def test_multitrack_export_matches_the_timeline(self):
        c = self.ctl()
        c.insert_media(self.p("hd25.mp4"), 0, 0.0)               # V1 rojo 0-3 con audio 440 Hz
        c.insert_media(self.p("blue.mp4"), 1, 1.0)               # V2 azul 1-3
        with c.transaction():
            c.project.add_text(0.5, 3.0, "Hola", 2)               # texto en V3; dura hasta 3,5 s
        out = self.render(c)
        info = probe(out)
        self.assertAlmostEqual(info.duration, c.project.duration, delta=0.3)
        self.assertEqual((info.width, info.height), (640, 360))   # preset a mitad de resolución de 1280x720
        r0 = pixel(out, 0.2)
        r2 = pixel(out, 2.0)
        self.assertGreater(r0[0], 150)                            # rojo
        self.assertGreater(r2[2], 150)                            # azul encima
        self.assertGreater(loudness(out, 0.2, 0.5), -30)

    def test_disabled_clip_is_not_exported_and_zero_volume_is_silent(self):
        c = self.ctl()
        ids = c.insert_media(self.p("hd25.mp4"), 0, 0.0)
        audio = next(i for i in ids if c.project.clip(i).kind == "audio")
        c.set_props(audio, volume=0.0)
        c.insert_media(self.p("blue.mp4"), 1, 0.0)
        c.select([next(i for i in c.project.clips if i.kind == "video" and i.track == 1).id])
        c.toggle_enable()                                         # el azul de V2 se desactiva → se ve el rojo
        out = self.render(c)
        px = pixel(out, 1.0)
        self.assertGreater(px[0], 150)
        self.assertLess(px[2], 100)
        self.assertLess(loudness(out, 0.2, 1.0), -60)

    def test_range_lift_extract_then_export_duration(self):
        c = self.ctl()
        c.insert_media(self.p("hd25.mp4"), 0, 0.0)                # 3 s
        c.set_seq_in(1.0)
        c.set_seq_out(2.0)
        c.extract_range()
        out = self.render(c)
        self.assertAlmostEqual(probe(out).duration, 2.0, delta=0.3)

    def test_audio_only_export_mixes_every_track(self):
        c = self.ctl()
        c.insert_media(self.p("hd25.mp4"), 0, 0.0)                # 3 s con tono de 440 Hz
        c.insert_media(self.p("tono.wav"), c.project.first_track("audio") + 1, 0.0)   # 4 s en otra pista
        for ext, codec in ((".wav", "pcm_s16le"), (".mp3", "mp3"), (".m4a", "aac")):
            out = render_project(c.project, self.p("mezcla" + ext))
            info = probe(out)
            self.assertFalse(info.has_video, ext)
            self.assertEqual((info.acodec, info.sample_rate, info.channels), (codec, 48000, 2), ext)
            self.assertAlmostEqual(info.duration, 4.0, delta=0.15)
            self.assertGreater(loudness(out, 3.2, 0.5), -30, ext)   # al final solo suena la segunda pista
        out = render_project(c.project, self.p("tramo.wav"), in_out=(1.0, 2.5))
        self.assertAlmostEqual(probe(out).duration, 1.5, delta=0.1)

    def test_gpu_profile_without_a_gpu_still_exports_via_fallback(self):
        """Un perfil que cree tener NVENC (pero la máquina no lo tiene) debe terminar igual gracias al respaldo en CPU."""
        prof = hw.HardwareProfile(gpus=[hw.GpuInfo("NVIDIA GeForce RTX 3060 Ti", "560", 8192)],
                                  working={"h264_nvenc": True, "libx264": True}, hwaccels=["cuda"])
        c = self.ctl()
        c.insert_media(self.p("hd25.mp4"), 0, 0.0)
        opts = ex.render_options("Estándar (H.264)", prof)
        self.assertEqual(opts["video_args"][1], "h264_nvenc")
        out = str(self.d / "fb.mp4")
        render_project(c.project, out, **opts)                    # con GPU real: NVENC; sin GPU: cae a libx264
        info = probe(out)
        self.assertTrue(info.has_video and info.has_audio)
        self.assertAlmostEqual(info.duration, 3.0, delta=0.3)

    def test_h265_preset_produces_hevc_when_available(self):
        encoders = hw.ffmpeg_encoders()
        if "libx265" not in encoders:
            self.skipTest("este FFmpeg no trae libx265")
        c = self.ctl()
        c.insert_media(self.p("blue.mp4"), 0, 0.0)
        prof = hw.HardwareProfile(working={"libx265": True, "libx264": True})
        out = str(self.d / "h265.mp4")
        render_project(c.project, out, **ex.render_options("Alta calidad (H.265 / HEVC)", prof), )
        res = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                              "-of", "csv=p=0", out], capture_output=True, text=True)
        self.assertEqual(res.stdout.strip(), "hevc")


if __name__ == "__main__":
    unittest.main()
