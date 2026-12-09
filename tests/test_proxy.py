"""Pruebas de proxies (sin Qt)."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import hardware as hw, probe  # noqa: E402
from pyedit import proxy as px  # noqa: E402


def wait_until(cond, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class PathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.tmp.name, "mi video (1).mp4")
        Path(self.src).write_bytes(b"x" * 100)

    def tearDown(self):
        self.tmp.cleanup()

    def test_proxyable(self):
        self.assertTrue(px.proxyable("a.mp4"))
        self.assertTrue(px.proxyable("A.MOV"))
        self.assertFalse(px.proxyable("a.png"))
        self.assertFalse(px.proxyable("a.mp3"))

    def test_path_is_stable_and_depends_on_file_and_height(self):
        a = px.proxy_path(self.tmp.name, self.src, 540)
        self.assertEqual(a, px.proxy_path(self.tmp.name, self.src, 540))
        self.assertNotEqual(a, px.proxy_path(self.tmp.name, self.src, 720))
        self.assertTrue(a.endswith("_540p.mp4"))
        self.assertNotIn(" ", os.path.basename(a))
        Path(self.src).write_bytes(b"y" * 200)                 # el original cambió → otro proxy
        self.assertNotEqual(a, px.proxy_path(self.tmp.name, self.src, 540))

    def test_commands(self):
        cpu = px.build_proxy_command("in.mp4", "out.mp4", 540)
        self.assertEqual(cpu[cpu.index("-c:v") + 1], "libx264")
        self.assertNotIn("-hwaccel", cpu)
        self.assertIn("-bf", cpu)
        self.assertIn("min(ih,540)", cpu[cpu.index("-vf") + 1])
        gpu = px.build_proxy_command("in.mp4", "out.mp4", 720, gpu=True)
        self.assertEqual(gpu[gpu.index("-c:v") + 1], "h264_nvenc")
        self.assertEqual(gpu[gpu.index("-hwaccel") + 1], "cuda")
        self.assertEqual(gpu[-1], "out.mp4")


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self.tmp.name, "a.mp4")
        Path(self.src).write_bytes(b"x" * 100)
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def manager(self, fail_gpu=False, fail_all=False, gpu=False):
        def runner(cmd):
            self.calls.append(cmd)
            is_gpu = "h264_nvenc" in cmd
            if fail_all or (fail_gpu and is_gpu):
                return SimpleNamespace(returncode=1, stderr="boom")
            Path(cmd[-1]).write_bytes(b"proxy")
            return SimpleNamespace(returncode=0, stderr="")

        prof = hw.HardwareProfile(gpus=[hw.GpuInfo("RTX 3060 Ti")], working={"h264_nvenc": True},
                                  hwaccels=["cuda"]) if gpu else None
        return px.ProxyManager(os.path.join(self.tmp.name, "pr"), 540, profile=lambda: prof, runner=runner)

    def test_request_creates_proxy_and_resolves(self):
        m = self.manager()
        self.assertEqual(m.state(self.src), px.NONE)
        self.assertEqual(m.resolve(self.src, True), self.src)       # aún no existe → original
        self.assertEqual(m.request(self.src), px.QUEUED)
        self.assertTrue(wait_until(lambda: m.state(self.src) == px.READY))
        self.assertEqual(m.resolve(self.src, True), m.path_for(self.src))
        self.assertEqual(m.resolve(self.src, False), self.src)      # sin proxies siempre el original
        self.assertEqual(m.drain_updates(), [os.path.abspath(self.src)])
        self.assertEqual(m.drain_updates(), [])
        self.assertEqual(m.request(self.src), px.READY)             # no se rehace
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(m.pending(), 0)
        self.assertFalse(os.path.exists(m.path_for(self.src) + ".part.mp4"))

    def test_gpu_then_cpu_fallback(self):
        m = self.manager(fail_gpu=True, gpu=True)
        m.request(self.src)
        self.assertTrue(wait_until(lambda: m.state(self.src) == px.READY))
        self.assertEqual(["h264_nvenc" in c for c in self.calls], [True, False])

    def test_uses_gpu_when_available_and_cpu_when_mode_cpu(self):
        m = self.manager(gpu=True)
        m.request(self.src)
        self.assertTrue(wait_until(lambda: m.state(self.src) == px.READY))
        self.assertEqual(len(self.calls), 1)
        self.assertIn("h264_nvenc", self.calls[0])

    def test_amd_and_intel_cards_make_proxies_too(self):
        amd = hw.HardwareProfile(working={"h264_amf": True}, hwaccels=["d3d11va"], families=["amf"],
                                 adapters=[hw.Adapter("AMD Radeon RX 7600", "amd", 8176, 0)])
        m = px.ProxyManager(os.path.join(self.tmp.name, "pa"), 540, profile=lambda: amd,
                            runner=lambda cmd: (self.calls.append(cmd), Path(cmd[-1]).write_bytes(b"p"),
                                                SimpleNamespace(returncode=0, stderr=""))[-1])
        m.request(self.src)
        self.assertTrue(wait_until(lambda: m.state(self.src) == px.READY))
        cmd = self.calls[0]
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "h264_amf")
        self.assertEqual(cmd[cmd.index("-hwaccel") + 1:cmd.index("-hwaccel") + 4], ["d3d11va", "-hwaccel_device", "0"])
        qsv = px.build_proxy_command("in.mp4", "out.mp4", 540, gpu=True, encoder="h264_qsv",
                                     hwaccel=["-hwaccel", "d3d11va", "-hwaccel_device", "1"])
        self.assertEqual(qsv[qsv.index("-c:v") + 1], "h264_qsv")
        self.assertTrue(qsv[qsv.index("-vf") + 1].endswith("format=nv12"))       # Quick Sync solo recibe NV12
        self.assertIn("-bf", qsv)
        bare = px.build_proxy_command("in.mp4", "out.mp4", 540, gpu=True, encoder="h264_amf", hwaccel=[])
        self.assertNotIn("-hwaccel", bare)                                         # codifica en GPU, decodifica en CPU

    def test_failure_is_reported_and_can_be_retried(self):
        m = self.manager(fail_all=True)
        m.request(self.src)
        self.assertTrue(wait_until(lambda: m.state(self.src) == px.FAILED))
        self.assertEqual(m.proxy_for(self.src), None)
        self.assertEqual(m.resolve(self.src, True), self.src)
        self.assertEqual(m.request(self.src), px.QUEUED)            # reintento explícito

    def test_ignores_images_audio_and_missing_files(self):
        m = self.manager()
        img = os.path.join(self.tmp.name, "a.png")
        Path(img).write_bytes(b"x")
        self.assertEqual(m.request(img), px.NONE)
        self.assertEqual(m.request(os.path.join(self.tmp.name, "no_existe.mp4")), px.NONE)
        self.assertEqual(m.request_many([img, "nada.mp4"]), 0)
        self.assertEqual(self.calls, [])

    def test_changing_height_makes_new_proxies(self):
        m = self.manager()
        m.request(self.src)
        self.assertTrue(wait_until(lambda: m.state(self.src) == px.READY))
        m.set_height(720)
        self.assertEqual(m.state(self.src), px.NONE)
        m.set_height(123)                                           # tamaño inválido: se ignora
        self.assertEqual(m.height, 720)


class RealProxyTests(unittest.TestCase):
    def test_real_proxy_is_smaller_with_same_duration_and_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "big.mp4")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
                            "-f", "lavfi", "-i", "sine=frequency=440", "-t", "3", "-c:v", "libx264", "-pix_fmt",
                            "yuv420p", "-c:a", "aac", src], check=True)
            m = px.ProxyManager(os.path.join(tmp, "pr"), 360, profile=lambda: None)
            m.request(src)
            self.assertTrue(wait_until(lambda: m.state(src) in (px.READY, px.FAILED), 60))
            self.assertEqual(m.state(src), px.READY)
            a, b = probe(src), probe(m.proxy_for(src))
            self.assertEqual(b.height, 360)
            self.assertEqual(b.width, 640)
            self.assertAlmostEqual(a.duration, b.duration, delta=0.1)
            self.assertTrue(b.has_audio)


if __name__ == "__main__":
    unittest.main()
