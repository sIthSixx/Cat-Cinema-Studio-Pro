"""Pruebas de la aceleración por hardware (sin necesitar una GPU: se usan ejecutores falsos)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import export_logic as ex  # noqa: E402
from pyedit import Project, build_render_command, hardware as hw, probe, render_project  # noqa: E402

SMI_OUT = ("NVIDIA GeForce RTX 3060 Ti, 560.94, 8192\n"
           "NVIDIA GeForce RTX 3060 Laptop GPU, 560.94, 6144\n")
ENCODERS_OUT = """Encoders:
 V..... = Video
 ------
 V....D libx264              libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10 (codec h264)
 V....D libx265              libx265 H.265 / HEVC (codec hevc)
 V..... libsvtav1            SVT-AV1(Scalable Video Technology for AV1) encoder (codec av1)
 V....D h264_nvenc           NVIDIA NVENC H.264 encoder (codec h264)
 V....D hevc_nvenc           NVIDIA NVENC hevc encoder (codec hevc)
 V....D av1_nvenc            NVIDIA NVENC av1 encoder (codec av1)
 A....D aac                  AAC (Advanced Audio Coding)
"""
HWACCELS_OUT = "Hardware acceleration methods:\ncuda\nvaapi\nqsv\n"


def fake_runner(smi=True, nvenc_ok=("h264_nvenc", "hevc_nvenc", "av1_nvenc")):
    calls = []

    def run(cmd, timeout=8.0):
        calls.append(list(cmd))
        name = os.path.basename(cmd[0])
        if "nvidia-smi" in name:
            return SimpleNamespace(returncode=0 if smi else 9, stdout=SMI_OUT if smi else "")
        if "-encoders" in cmd:
            return SimpleNamespace(returncode=0, stdout=ENCODERS_OUT)
        if "-hwaccels" in cmd:
            return SimpleNamespace(returncode=0, stdout=HWACCELS_OUT)
        encoder = cmd[cmd.index("-c:v") + 1]
        return SimpleNamespace(returncode=0 if encoder in nvenc_ok else 1, stdout="")

    run.calls = calls
    return run


class ParsingTests(unittest.TestCase):
    def test_nvidia_smi(self):
        gpus = hw.parse_nvidia_smi(SMI_OUT)
        self.assertEqual([g.name for g in gpus], ["NVIDIA GeForce RTX 3060 Ti", "NVIDIA GeForce RTX 3060 Laptop GPU"])
        self.assertEqual(gpus[0].vram_mb, 8192)
        self.assertTrue(all(g.is_rtx for g in gpus))
        self.assertEqual(gpus[0].generation, "RTX 30")
        self.assertIn("8 GB", gpus[0].label())

    def test_gtx_and_garbage(self):
        g = hw.parse_nvidia_smi("NVIDIA GeForce GTX 1650, 551.23, 4096\n\n,,\n")
        self.assertEqual(len(g), 1)
        self.assertFalse(g[0].is_rtx)
        self.assertTrue(g[0].is_gtx)
        self.assertEqual(g[0].generation, "GTX 16")
        self.assertEqual(hw.parse_nvidia_smi(""), [])
        self.assertEqual(hw.parse_nvidia_smi("X, , abc")[0].vram_mb, 0)

    def test_encoders_and_hwaccels(self):
        names = hw.parse_encoders(ENCODERS_OUT)
        self.assertIn("h264_nvenc", names)
        self.assertIn("libx264", names)
        self.assertNotIn("aac", names)                      # solo video
        self.assertEqual(hw.parse_hwaccels(HWACCELS_OUT), ["cuda", "vaapi", "qsv"])


class ProfileTests(unittest.TestCase):
    def test_gpu_with_working_nvenc(self):
        run = fake_runner()
        orig = hw._nvidia_smi_path
        hw._nvidia_smi_path = lambda: "nvidia-smi"
        try:
            prof = hw.build_profile(run)
        finally:
            hw._nvidia_smi_path = orig
        self.assertTrue(prof.has_nvidia and prof.has_rtx and prof.cuda_decode)
        self.assertEqual(prof.gpu_encoder("h264"), "h264_nvenc")
        self.assertEqual(prof.available_codecs(), ["h264", "hevc", "av1"])
        self.assertIn("RTX detectada", prof.summary())
        self.assertEqual(hw.choose_encoder("h264", prof), "h264_nvenc")
        self.assertEqual(hw.choose_encoder("h264", prof, "cpu"), "libx264")
        self.assertEqual(hw.decode_args(prof), ["-hwaccel", "cuda"])
        self.assertEqual(hw.decode_args(prof, "cpu"), [])

    def test_nvenc_that_does_not_work_is_not_used(self):
        orig = hw._nvidia_smi_path
        hw._nvidia_smi_path = lambda: "nvidia-smi"
        try:
            prof = hw.build_profile(fake_runner(nvenc_ok=()))
        finally:
            hw._nvidia_smi_path = orig
        self.assertTrue(prof.has_nvidia)
        self.assertIsNone(prof.gpu_encoder("h264"))
        self.assertEqual(hw.choose_encoder("h264", prof), "libx264")
        self.assertIn("NVENC no respondió", prof.summary())

    def test_no_gpu_never_probes_nvenc(self):
        run = fake_runner(smi=False)
        orig = hw._nvidia_smi_path
        hw._nvidia_smi_path = lambda: "nvidia-smi"
        try:
            prof = hw.build_profile(run)
        finally:
            hw._nvidia_smi_path = orig
        self.assertFalse(prof.has_nvidia)
        self.assertFalse(any("-c:v" in c for c in run.calls))
        self.assertEqual(hw.choose_encoder("hevc", prof), "libx265")
        self.assertEqual(hw.decode_args(prof), [])
        self.assertIn("CPU", prof.summary())

    def test_no_profile_means_cpu(self):
        self.assertEqual(hw.choose_encoder("h264", None), "libx264")
        self.assertEqual(hw.decode_args(None), [])

    def test_missing_nvidia_smi_and_ffmpeg(self):
        self.assertEqual(hw.detect_gpus(smi=None, runner=lambda *a, **k: 1 / 0) if hw._nvidia_smi_path() else [], [])

        def boom(cmd, timeout=8.0):
            raise OSError("no existe")
        self.assertEqual(hw.ffmpeg_encoders(boom), [])
        self.assertFalse(hw.probe_encoder("h264_nvenc", boom))
        self.assertFalse(hw.build_profile(boom).ffmpeg_ok)


class ArgumentTests(unittest.TestCase):
    def test_nvenc_args(self):
        a = hw.video_codec_args("h264_nvenc", 18, "slow")
        self.assertEqual(a[:2], ["-c:v", "h264_nvenc"])
        self.assertEqual(a[a.index("-preset") + 1], "p6")
        self.assertEqual(a[a.index("-cq") + 1], "19")
        self.assertIn("yuv420p", a)
        self.assertIn("hvc1", hw.video_codec_args("hevc_nvenc", 20, "medium"))
        self.assertEqual(hw.video_codec_args("av1_nvenc", 24, "fast")[1], "av1_nvenc")

    def test_cpu_args(self):
        self.assertEqual(hw.video_codec_args("libx264", 20, "slow"),
                         ["-c:v", "libx264", "-preset", "slow", "-crf", "20", "-pix_fmt", "yuv420p"])
        self.assertEqual(hw.video_codec_args("libx265", 20, "fast")[1], "libx265")
        self.assertEqual(hw.video_codec_args("libsvtav1", 24, "medium")[1], "libsvtav1")

    def test_cq_is_clamped(self):
        self.assertEqual(hw.video_codec_args("h264_nvenc", 99, "slow")[hw.video_codec_args("h264_nvenc", 99, "slow").index("-cq") + 1], "51")


class ExportOptionTests(unittest.TestCase):
    def profile(self, working=True):
        gpu = hw.GpuInfo("NVIDIA GeForce RTX 3060 Ti", "560", 8192)
        w = {"libx264": True, "libx265": True, "libsvtav1": True}
        if working:
            w.update({"h264_nvenc": True, "hevc_nvenc": True, "av1_nvenc": True})
        return hw.HardwareProfile(gpus=[gpu], working=w, hwaccels=["cuda"])

    def test_render_options_with_gpu(self):
        o = ex.render_options("Estándar (H.264)", self.profile())
        self.assertEqual(o["video_args"][1], "h264_nvenc")
        self.assertEqual(o["hwaccel_args"], ["-hwaccel", "cuda"])
        self.assertEqual(o["fallback_video_args"][1], "libx264")
        self.assertEqual(ex.encoder_label("Estándar (H.264)", self.profile()), "H.264 · NVENC (GPU NVIDIA)")

    def test_render_options_cpu_and_none(self):
        for prof, mode in ((self.profile(), "cpu"), (None, "auto"), (self.profile(False), "auto")):
            o = ex.render_options("Estándar (H.264)", prof, mode)
            self.assertEqual(o["video_args"][1], "libx264")
            self.assertNotIn("fallback_video_args", o)
            self.assertNotIn("hwaccel_args", o)
        self.assertEqual(ex.encoder_label("Estándar (H.264)", None), "H.264 · CPU")

    def test_available_presets(self):
        self.assertTrue(all(ex.preset_codec(n) == "h264" for n in ex.available_presets(None)))
        self.assertEqual(set(ex.available_presets(self.profile())), set(ex.PRESETS))
        prof = self.profile(False)
        prof.working.pop("libsvtav1")
        self.assertNotIn("Archivo pequeño (AV1)", ex.available_presets(prof))

    def test_preset_options_stays_valid_render_arguments(self):
        import inspect
        accepted = set(inspect.signature(build_render_command).parameters)
        for name in ex.PRESETS:
            self.assertTrue(set(ex.render_options(name, self.profile())) <= accepted, name)
            self.assertNotIn("codec", ex.preset_options(name))


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.src = os.path.join(cls.tmp.name, "a.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "2", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", cls.src], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def project(self):
        p = Project(width=640, height=360, fps=30)
        p.insert_media(self.src, probe(self.src), 0, 0.0)
        return p

    def test_command_uses_given_video_args_and_hwaccel(self):
        with tempfile.TemporaryDirectory() as work:
            cmd, _ = build_render_command(self.project(), "o.mp4", work,
                                          video_args=["-c:v", "h264_nvenc", "-preset", "p5"],
                                          hwaccel_args=["-hwaccel", "cuda"])
        self.assertIn("h264_nvenc", cmd)
        self.assertNotIn("libx264", cmd)
        i = cmd.index("-hwaccel")
        self.assertEqual(cmd[i + 1], "cuda")
        self.assertEqual(cmd[i + 2], "-ss")                  # justo antes de la entrada de video
        self.assertEqual(cmd.count("-hwaccel"), 1)           # el audio no lo lleva

    def test_default_command_is_unchanged(self):
        with tempfile.TemporaryDirectory() as work:
            cmd, _ = build_render_command(self.project(), "o.mp4", work, crf=21, preset="fast")
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx264")
        self.assertEqual(cmd[cmd.index("-crf") + 1], "21")
        self.assertNotIn("-hwaccel", cmd)

    def test_gpu_encoder_failure_falls_back_to_cpu(self):
        """Con un codificador que no existe, el render debe reintentar en CPU y terminar bien."""
        out = os.path.join(self.tmp.name, "fb.mp4")
        render_project(self.project(), out, video_args=["-c:v", "codec_que_no_existe"],
                       fallback_video_args=hw.video_codec_args("libx264", 30, "ultrafast"))
        info = probe(out)
        self.assertTrue(info.has_video)
        self.assertAlmostEqual(info.duration, 2.0, delta=0.3)

    def test_failure_without_fallback_still_raises(self):
        from pyedit import EditorError
        out = os.path.join(self.tmp.name, "nofb.mp4")
        with self.assertRaises(EditorError):
            render_project(self.project(), out, video_args=["-c:v", "codec_que_no_existe"])


if __name__ == "__main__":
    unittest.main()
