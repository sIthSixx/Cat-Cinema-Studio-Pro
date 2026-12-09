"""Formatos de salida (MP4, MOV, MKV, WebM, GIF y solo audio) y tasa de bits: argumentos y exportaciones reales."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import Project, formats, probe, render_project  # noqa: E402
from pyedit import hardware as hw  # noqa: E402
from pyedit.project import build_render_command  # noqa: E402

FAST = {"crf": 30, "preset": "ultrafast", "scale": 0.5}


def streams(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "format=duration,bit_rate:stream=codec_type,codec_name,width,height,profile,"
                          "sample_rate,channels,bits_per_sample",
                          "-of", "json", path], capture_output=True, text=True).stdout
    return json.loads(out)


def has_encoder(name):
    out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return f" {name} " in out


class Args(unittest.TestCase):
    def test_containers(self):
        self.assertEqual(formats.container_args("a.mp4"), ["-movflags", "+faststart"])      # el MP4 de siempre
        self.assertEqual(formats.container_args("a.MOV"), ["-movflags", "+faststart"])
        self.assertEqual(formats.container_args("a.mkv"), [])
        self.assertEqual(formats.container_args("a.webm", "Peli"), ["-metadata", "title=Peli"])
        self.assertEqual(formats.container_args("a.m4a", "Peli"), ["-movflags", "+faststart", "-metadata", "title=Peli"])

    def test_sound_of_each_format(self):
        self.assertEqual(formats.audio_args("a.mp4"), ["-c:a", "aac", "-b:a", "192k"])        # lo de siempre
        self.assertEqual(formats.audio_args("a.mkv", "256k"), ["-c:a", "aac", "-b:a", "256k"])
        self.assertEqual(formats.audio_args("a.webm"), ["-c:a", "libopus", "-b:a", "160k"])
        self.assertEqual(formats.audio_args("a.mov", None, ["-c:v", "prores_ks"]), ["-c:a", "pcm_s16le"])
        self.assertEqual(formats.audio_args("a.gif"), ["-an"])
        self.assertEqual(formats.audio_only_args("a.mp3"), ["-c:a", "libmp3lame", "-b:a", "320k"])
        self.assertEqual(formats.audio_only_args("a.mp3", 128), ["-c:a", "libmp3lame", "-b:a", "128k"])
        self.assertEqual(formats.audio_only_args("a.flac"), ["-c:a", "flac"])
        self.assertEqual(formats.audio_only_args("a.wav", "999k"), ["-c:a", "pcm_s16le"])  # sin pérdida: sin tasa
        self.assertEqual(formats.audio_label("a.webm"), "Opus 160 kbps")
        self.assertEqual(formats.audio_label("a.gif"), "Sin sonido")
        self.assertEqual(formats.kbps_of("raro", "aac"), 192)
        self.assertTrue(formats.is_audio_only("C:/x/MEZCLA.FLAC") and not formats.is_audio_only(".mkv"))

    def test_sample_rate_channels_and_depth(self):
        self.assertEqual(formats.sample_args("a.mp4"), ["-ar", "48000"])                  # lo de siempre
        self.assertEqual(formats.sample_args("a.mp4", 44100, 1), ["-ar", "44100", "-ac", "1"])
        self.assertEqual(formats.sample_args("a.webm", 44100), ["-ar", "48000"])          # Opus: siempre 48 kHz
        self.assertEqual(formats.sample_args("a.wav", 22050, 2), ["-ar", "48000"])       # no válida: la de siempre
        self.assertEqual(formats.audio_only_args("a.wav", None, 24), ["-c:a", "pcm_s24le"])
        self.assertEqual(formats.audio_only_args("a.mp3", None, 24), ["-c:a", "libmp3lame", "-b:a", "320k"])
        self.assertEqual(formats.audio_args("a.mov", None, ["-c:v", "prores_ks"], 24), ["-c:a", "pcm_s24le"])
        self.assertEqual(formats.audio_label("a.wav", None, None, 24), "PCM 24 bits")
        self.assertEqual(formats.sound_text(44100, 1), "44,1 kHz mono")
        self.assertEqual(formats.sound_text(), "48 kHz estéreo")
        self.assertEqual(formats.pcm_kbps(), 1536)
        self.assertTrue(formats.has_bit_depth("pcm") and not formats.has_bit_depth("flac"))

    def test_render_command_by_format(self):
        p = Project(width=320, height=180, fps=30)
        p.add_text(0.0, 1.0, text="x")
        with tempfile.TemporaryDirectory() as d:
            mp4, _ = build_render_command(p, os.path.join(d, "o.mp4"), d)
            self.assertIn("-c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p -c:a aac -b:a 192k -ar 48000 "
                          "-movflags +faststart -t", " ".join(mp4))                  # el MP4 de siempre, sin título
            webm, _ = build_render_command(p, os.path.join(d, "o.webm"), d)
            self.assertIn("libvpx-vp9", webm)                                  # sin códec elegido: el del formato
            self.assertIn("libopus", webm)
            gif, _ = build_render_command(p, os.path.join(d, "o.gif"), d, gif_fps=15)
            if "graph.txt" in gif:
                graph = open(os.path.join(d, "graph.txt"), encoding="utf-8").read()
            else:
                graph = gif[gif.index("-filter_complex") + 1]
            self.assertIn("palettegen=stats_mode=single", graph)
            self.assertIn("fps=15.0000", graph)
            self.assertIn("-an", gif)
            self.assertEqual(gif[gif.index("-loop") + 1], "0")
            prores, _ = build_render_command(p, os.path.join(d, "o.mov"), d,
                                             video_args=hw.video_codec_args("prores_ks"))
            self.assertIn("pcm_s16le", prores)


class RateArgs(unittest.TestCase):
    VBR = {"mode": "vbr", "kbps": 8000, "max_kbps": 12000}
    CBR = {"mode": "cbr", "kbps": 6000}

    def test_quality_mode_is_unchanged(self):
        self.assertEqual(hw.video_codec_args("libx264", 22, "medium"),
                         ["-c:v", "libx264", "-preset", "medium", "-crf", "22", "-pix_fmt", "yuv420p"])
        self.assertEqual(hw.video_codec_args("h264_nvenc", 22, "medium", rate={"mode": "quality"}),
                         hw.video_codec_args("h264_nvenc", 22, "medium"))

    def test_every_encoder_takes_the_rate(self):
        for enc in ("libx264", "libx265", "h264_nvenc", "hevc_nvenc", "av1_nvenc", "h264_amf", "hevc_amf",
                    "h264_qsv", "hevc_qsv", "libsvtav1", "libvpx-vp9"):
            args = hw.video_codec_args(enc, 22, "medium", rate=self.VBR)
            self.assertEqual(args[args.index("-b:v") + 1], "8000k", enc)
            self.assertEqual(args[args.index("-maxrate") + 1], "12000k", enc)
            for quality_flag in ("-crf", "-cq", "-global_quality"):
                self.assertNotIn(quality_flag, args, enc)
        cbr = hw.video_codec_args("h264_nvenc", 22, "medium", rate=self.CBR)
        self.assertEqual(cbr[cbr.index("-rc") + 1], "cbr")
        self.assertEqual(cbr[cbr.index("-maxrate") + 1], "6000k")
        self.assertIn("nal-hrd=cbr", hw.video_codec_args("libx264", 22, "medium", rate=self.CBR))
        amf = hw.video_codec_args("h264_amf", 22, "medium", rate=self.VBR)
        self.assertEqual(amf[amf.index("-rc") + 1], "vbr_peak")
        qsv = hw.video_codec_args("h264_qsv", 22, "medium", rate=self.CBR)
        self.assertEqual(qsv[qsv.index("-minrate") + 1], "6000k")

    def test_prores_and_gif_have_their_own(self):
        self.assertEqual(hw.video_codec_args("prores_ks", rate=self.VBR)[:4], ["-c:v", "prores_ks", "-profile:v", "3"])
        self.assertEqual(hw.video_codec_args("gif"), [])
        self.assertEqual(hw.choose_encoder("vp9", None), "libvpx-vp9")
        self.assertEqual(hw.choose_encoder("prores", None, "auto"), "prores_ks")


class RealExports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmp.name)
        cls.src = str(cls.d / "src.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", cls.src], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def project(self):
        p = Project(name="Formatos", width=640, height=360, fps=25.0)
        p.insert_media(self.src, probe(self.src), 0, 0.0)
        return p

    def export(self, name, **kw):
        out = str(self.d / name)
        render_project(self.project(), out, **{**FAST, **kw})
        return out, streams(out)

    @staticmethod
    def kinds(info):
        return {s["codec_type"]: s["codec_name"] for s in info["streams"]}

    def test_mov_mkv_and_webm(self):
        _, info = self.export("a.mov")
        self.assertEqual(self.kinds(info), {"video": "h264", "audio": "aac"})
        _, info = self.export("a.mkv", audio_bitrate="128k")
        self.assertEqual(self.kinds(info), {"video": "h264", "audio": "aac"})
        if has_encoder("libvpx-vp9") and has_encoder("libopus"):
            _, info = self.export("a.webm", video_args=hw.video_codec_args("libvpx-vp9", 40, "ultrafast"))
            self.assertEqual(self.kinds(info), {"video": "vp9", "audio": "opus"})
            self.assertAlmostEqual(float(info["format"]["duration"]), 2.0, delta=0.15)

    def test_prores_master(self):
        _, info = self.export("master.mov", video_args=hw.video_codec_args("prores_ks"))
        self.assertEqual(self.kinds(info), {"video": "prores", "audio": "pcm_s16le"})
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        self.assertEqual(v["profile"], "HQ")

    def test_gif(self):
        out, info = self.export("anim.gif", gif_fps=10, scale=0.25)
        self.assertEqual(self.kinds(info), {"video": "gif"})                   # sin sonido
        v = info["streams"][0]
        self.assertEqual((v["width"], v["height"]), (160, 90))
        n = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                            "stream=nb_read_frames", "-of", "csv=p=0", out], capture_output=True, text=True).stdout
        self.assertAlmostEqual(int(n.strip().strip(",")), 20, delta=2)         # 2 s a 10 fps

    def test_audio_only_flac_and_mp3_rate(self):
        _, info = self.export("mezcla.flac")
        self.assertEqual(self.kinds(info), {"audio": "flac"})
        _, info = self.export("mezcla.mp3", audio_bitrate="128k")
        self.assertEqual(self.kinds(info), {"audio": "mp3"})
        self.assertAlmostEqual(int(info["format"]["bit_rate"]) / 1000, 128, delta=8)

    def test_audio_rate_channels_and_depth_for_real(self):
        def audio(info):
            return next(s for s in info["streams"] if s["codec_type"] == "audio")
        a = audio(self.export("voz.wav", audio_rate=44100, audio_channels=1, audio_bits=24)[1])
        self.assertEqual((a["codec_name"], a["sample_rate"], a["channels"]), ("pcm_s24le", "44100", 1))
        a = audio(self.export("musica.mp4", audio_rate=44100, audio_channels=1, audio_bitrate="128k")[1])
        self.assertEqual((a["codec_name"], a["sample_rate"], a["channels"]), ("aac", "44100", 1))
        a = audio(self.export("normal.mp4")[1])                                  # sin elegir nada: lo de siempre
        self.assertEqual((a["codec_name"], a["sample_rate"], a["channels"]), ("aac", "48000", 2))
        a = audio(self.export("master24.mov", video_args=hw.video_codec_args("prores_ks"), audio_bits=24)[1])
        self.assertEqual(a["codec_name"], "pcm_s24le")
        if has_encoder("libopus") and has_encoder("libvpx-vp9"):
            a = audio(self.export("web.webm", audio_rate=44100,
                                  video_args=hw.video_codec_args("libvpx-vp9", 40, "ultrafast"))[1])
            self.assertEqual((a["codec_name"], a["sample_rate"]), ("opus", "48000"))

    def test_video_bitrate_vbr_and_cbr(self):
        for rate in ({"mode": "vbr", "kbps": 1500, "max_kbps": 2250}, {"mode": "cbr", "kbps": 1500}):
            out, _ = self.export(f"tasa_{rate['mode']}.mp4", scale=1.0,
                                 video_args=hw.video_codec_args("libx264", 22, "ultrafast", rate=rate))
            v = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=bit_rate",
                                "-of", "csv=p=0", out], capture_output=True, text=True).stdout
            self.assertAlmostEqual(int(v.strip()) / 1000, 1500, delta=1500 * 0.35, msg=rate["mode"])


class ExportNames(unittest.TestCase):
    def test_extension_helpers(self):
        from editor import export_logic as ex
        self.assertEqual(ex.with_extension("C:/v/peli.mp4", ".mov"), "C:/v/peli.mov")
        self.assertEqual(ex.with_extension("C:/v/peli.WEBM", ".gif"), "C:/v/peli.gif")
        self.assertEqual(ex.with_extension("C:/v/mi.peli", ".mkv"), "C:/v/mi.peli.mkv")
        self.assertEqual(ex.container_ext(ex.DEFAULT_CONTAINER), ".mp4")
        self.assertEqual(sorted(ex.CONTAINERS.values()),
                         [".flac", ".gif", ".m4a", ".mkv", ".mov", ".mp3", ".mp4", ".wav", ".webm"])
        self.assertEqual(ex.with_extension("C:/v/mezcla.mp4", ".flac"), "C:/v/mezcla.flac")
        self.assertTrue(ex.is_audio_only(".MP3") and ex.is_audio_only(".flac") and not ex.is_audio_only(".gif"))
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(ex.suggest_output("Peli", d, ".webm").endswith("Peli.webm"))

    def test_quality_list_follows_the_format(self):
        from editor import export_logic as ex
        prof = hw.HardwareProfile(ffmpeg_ok=True)
        for enc in ("libx264", "libx265", "libsvtav1", "libvpx-vp9", "prores_ks", "gif"):
            prof.working[enc] = True
        mov = ex.available_presets(prof, "cpu", ".mov")
        self.assertIn("ProRes 422 HQ (para seguir editando)", mov)
        self.assertNotIn("Archivo pequeño (AV1)", mov)                          # AV1 no va en MOV
        self.assertEqual(ex.available_presets(prof, "cpu", ".webm"), ["Archivo pequeño (AV1)", "Web (VP9)"])
        self.assertTrue(all(ex.preset_codec(n) == "gif" for n in ex.available_presets(prof, "cpu", ".gif")))
        self.assertNotIn("Web (VP9)", ex.available_presets(prof, "cpu", ".mp4"))
        prof.working.pop("libvpx-vp9")
        prof.working.pop("libsvtav1")
        self.assertEqual(ex.available_presets(prof, "cpu", ".webm"), [])        # sin codificador: el diálogo avisa
        self.assertIn("GIF animado (hasta 25 fps)", ex.available_presets(None, ext=".gif"))

    def test_rate_modes_and_suggestion(self):
        from editor import export_logic as ex
        self.assertEqual(ex.rate_modes("Estándar (H.264)"), ["quality", "vbr", "cbr"])
        self.assertEqual(ex.rate_modes("Archivo pequeño (AV1)"), ["quality", "vbr"])
        self.assertEqual(ex.rate_modes("ProRes 422 HQ (para seguir editando)"), [])
        self.assertEqual(ex.suggested_kbps(1920, 1080, 30, "Estándar (H.264)"), 8000)
        self.assertLess(ex.suggested_kbps(1920, 1080, 30, "Alta calidad (H.265 / HEVC)"), 8000)
        self.assertEqual(ex.suggested_kbps(100, 100, 30, "Estándar (H.264)"), 1000)    # nunca menos de 1 Mbps
        self.assertAlmostEqual(ex.estimate_mb(8000, 192, 60), 61.44, places=2)
        o = ex.render_options("Archivo pequeño (AV1)", None, "cpu", rate={"mode": "cbr", "kbps": 5000})
        self.assertIn("-crf", o["video_args"])                                  # CBR no aplica a AV1: calidad
        o = ex.render_options("Estándar (H.264)", None, "cpu", rate={"mode": "vbr", "kbps": 5000}, audio_kbps=256)
        self.assertEqual(o["video_args"][o["video_args"].index("-b:v") + 1], "5000k")
        self.assertEqual(o["audio_bitrate"], "256k")
        same = ex.render_options("Estándar (H.264)", None, "cpu", audio_rate=48000, audio_channels=2, audio_bits=16)
        self.assertEqual(same, ex.render_options("Estándar (H.264)", None, "cpu"))   # lo de siempre: nada de más
        o = ex.render_options("Estándar (H.264)", None, "cpu", audio_rate=44100, audio_channels=1, audio_bits=24)
        self.assertEqual((o["audio_rate"], o["audio_channels"], o["audio_bits"]), (44100, 1, 24))
        gif = ex.render_options("GIF ligero (mitad de tamaño, 15 fps)")
        self.assertNotIn("video_args", gif)
        self.assertEqual((gif["scale"], gif["gif_fps"]), (0.5, 15))

    def test_saved_presets_keep_rate_and_audio(self):
        from editor import enhance_logic as el
        from pyedit.enhance import EnhanceSettings
        with tempfile.TemporaryDirectory() as d:
            store = el.ExportPresetStore(os.path.join(d, "presets.json"))
            store.save("Pódcast", "Estándar (H.264)", EnhanceSettings(), "MP3 (.mp3) — solo audio",
                       rate={"mode": "vbr", "kbps": 5000, "max_kbps": 7500},
                       audio={"kbps": 128, "rate": 44100, "channels": 1, "bits": 16})
            got = el.ExportPresetStore(os.path.join(d, "presets.json")).get("Pódcast")
            self.assertEqual(got["rate"]["kbps"], 5000)
            self.assertEqual(got["audio"], {"kbps": 128, "rate": 44100, "channels": 1, "bits": 16})
            store.save("Viejo", "Estándar (H.264)", EnhanceSettings())
            self.assertEqual(store.get("Viejo")["audio"], {})                  # los guardados antes siguen valiendo

    def test_cat_is_gone(self):
        import importlib.util
        from editor.studio_state import MEDIA_EXTS
        from editor import export_logic as ex
        self.assertNotIn(".cat", MEDIA_EXTS)
        self.assertIn(".mkv", MEDIA_EXTS)
        self.assertNotIn(".cat", ex.CONTAINERS.values())
        self.assertIsNone(importlib.util.find_spec("pyedit.catformat"))


if __name__ == "__main__":
    unittest.main()
