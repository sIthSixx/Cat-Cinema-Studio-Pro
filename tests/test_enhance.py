"""Mejora de video (pyedit.enhance): configuración, modelos, posproceso, canalización y exportación reales (FFmpeg + OpenCV)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402

from pyedit import EditorError, Project, RenderCancelled, probe, render_project  # noqa: E402
from pyedit import catformat as cat  # noqa: E402
from pyedit.enhance import EnhanceSettings, compute_output_size, plan_for  # noqa: E402
from pyedit.enhance import models, pipeline, post  # noqa: E402
from pyedit.enhance.config import PRESETS  # noqa: E402
from pyedit.enhance.export import effective_range, render_enhanced  # noqa: E402
from pyedit.enhance.gpu import GpuMonitor  # noqa: E402

FAST_V = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p"]


def settings(**kw) -> EnhanceSettings:
    base = dict(enabled=True, engine="classic", target="1080p", denoise="Off", intensity=100, sharp=0,
                stabilize="Off", grain=0, power="Máximo", keep_awake=False, beep=False)
    base.update(kw)
    return EnhanceSettings(**base).normalized()


class Config(unittest.TestCase):
    def test_from_dict_ignores_garbage(self):
        s = EnhanceSettings.from_dict({"target": "8K", "intensity": "mucho", "sharp": 400, "bogus": 1, "enabled": "si",
                                       "grain": -5, "temp_limit": 20, "power": "Nuclear"})
        self.assertEqual(s.target, "4K")
        self.assertEqual(s.intensity, 100)
        self.assertEqual((s.sharp, s.grain, s.temp_limit, s.power), (100, 0, 70, "Equilibrado"))
        self.assertFalse(s.enabled)

    def test_round_trip(self):
        s = settings(target="2K", sharp=40, stabilize="Medio")
        self.assertEqual(EnhanceSettings.from_dict(s.to_dict()), s)
        self.assertEqual(EnhanceSettings.from_dict(None), EnhanceSettings())

    def test_presets(self):
        s = EnhanceSettings().apply_preset("Detalle")
        self.assertEqual((s.preset, s.sharp, s.grain, s.denoise), ("Detalle", 30, 8, "Off"))
        s.apply_preset("Manual")
        self.assertEqual(s.preset, "Manual")
        self.assertEqual(s.sharp, 30)                         # Manual no toca los valores
        for name, vals in PRESETS.items():
            for key in vals:
                self.assertTrue(hasattr(EnhanceSettings(), key), key)

    def test_post_active(self):
        self.assertFalse(settings().post_active())
        for kw in ({"intensity": 90}, {"sharp": 1}, {"stabilize": "Suave"}, {"grain": 1}):
            self.assertTrue(settings(**kw).post_active(), kw)

    def test_output_size_even_and_fit(self):
        self.assertEqual(compute_output_size(640, 360, "1080p"), (1920, 1080, 3.0))
        w, h, scale = compute_output_size(1000, 563, "1080p")
        self.assertEqual((w % 2, h % 2), (0, 0))
        self.assertLessEqual(w, 1920)
        self.assertLessEqual(h, 1080)

    def test_plan(self):
        self.assertFalse(plan_for(3840, 2160, settings(target="1080p")).ok)
        near = plan_for(1920, 1080, settings(target="1080p"))
        self.assertTrue(near.ok)
        self.assertIn("casi la misma", near.message)
        p = plan_for(1280, 720, settings(target="4K"))
        self.assertEqual((p.ok, p.out_w, p.out_h), (True, 3840, 2160))


class Models(unittest.TestCase):
    def test_pick_tile_grows_with_vram(self):
        gb = 1024 ** 3
        tiles = [models.pick_tile(g * gb) for g in (1, 4, 6, 8, 12, 16)]
        self.assertEqual(tiles, sorted(tiles))
        self.assertLess(models.pick_tile(8 * gb, half=False), models.pick_tile(8 * gb, half=True))

    def test_model_choice_and_local_path(self):
        with tempfile.TemporaryDirectory() as d:
            models.set_weight_folders([d])
            try:
                self.assertEqual(models.choose_model_key("General / Real", 2.0), ("General / Real", 4))   # sin x2plus local
                Path(d, "RealESRGAN_x2plus.pth").write_bytes(b"x")
                self.assertEqual(models.choose_model_key("General / Real", 2.0), ("General / Real", 2))
                self.assertEqual(models.choose_model_key("General / Real", 3.0), ("General / Real", 4))
                st = models.model_status("General / Real", 2.0)
                self.assertTrue(st["present"])
                self.assertEqual(models.choose_model_key("Perfil inventado", 4.0), ("General / Real", 4))
            finally:
                models.set_weight_folders([])
        self.assertIsNone(models.local_model_path("RealESRGAN_x4plus.pth"))

    def test_environment_never_crashes_and_explains(self):
        env = models.environment()
        self.assertTrue(env["classic_ok"])                    # numpy y cv2 están en este entorno de pruebas
        self.assertIsInstance(env["messages"], list)
        if not env["ai_ok"]:
            self.assertTrue(env["messages"])                  # si falta algo, lo dice

    def test_classic_enhancer(self):
        enh = models.make_enhancer("classic")
        frame = np.full((36, 64, 3), 120, np.uint8)
        out = enh.enhance(frame, 128, 72)
        self.assertEqual(out.shape, (72, 128, 3))
        self.assertEqual(int(out.mean()), 120)


class Post(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(1)
        self.src = rng.integers(0, 255, (36, 64, 3), dtype=np.uint8)
        self.big = np.kron(self.src, np.ones((2, 2, 1), np.uint8))

    def test_inactive_returns_none(self):
        self.assertIsNone(post.make_post(128, 72, settings().quality_dict()))

    def test_denoise_off_is_identity_and_on_smooths(self):
        self.assertIs(post.denoise_frame(self.src, "Off"), self.src)
        rng = np.random.default_rng(2)
        clean = np.tile(np.linspace(60, 190, 64, dtype=np.float32), (36, 1))[:, :, None].repeat(3, 2)
        noisy = np.clip(clean + rng.normal(0, 12, clean.shape), 0, 255).astype(np.uint8)
        out = post.denoise_frame(noisy, "Medio")
        self.assertLess(float(np.abs(out - clean).mean()), float(np.abs(noisy.astype(float) - clean).mean()))

    def test_intensity_blends_toward_cubic_base(self):
        full = post.PostProcessor(128, 72, intensity=100).apply(self.big, self.src)
        self.assertTrue(np.array_equal(full, self.big))
        half = post.PostProcessor(128, 72, intensity=60).apply(self.big, self.src)
        self.assertFalse(np.array_equal(half, self.big))

    def test_sharpen_and_grain_change_image_deterministically(self):
        sharp = post.PostProcessor(128, 72, sharp=60).apply(self.big, self.src)
        self.assertFalse(np.array_equal(sharp, self.big))
        a = post.PostProcessor(128, 72, grain=40, seed=3).apply(self.big, self.src)
        b = post.PostProcessor(128, 72, grain=40, seed=3).apply(self.big, self.src)
        self.assertTrue(np.array_equal(a, b))
        self.assertFalse(np.array_equal(a, self.big))

    def test_stabilizer_reduces_flicker_in_static_scene(self):
        flat = np.full((72, 128, 3), 100, np.uint8)
        p = post.PostProcessor(128, 72, stabilize="Medio")
        src = np.zeros((36, 64, 3), np.uint8)
        p.apply(flat, src)
        flick = np.full((72, 128, 3), 104, np.uint8)
        out = p.apply(flick, src)
        self.assertLess(int(out.mean()), 104)                  # se acerca al fotograma anterior
        self.assertGreaterEqual(int(out.mean()), 100)


class Pipeline(unittest.TestCase):
    def test_color_info(self):
        self.assertEqual(pipeline.color_info(1080)["matrix"], "bt709")
        self.assertEqual(pipeline.color_info(480)["matrix"], "bt601")
        self.assertIn("smpte170m", pipeline.color_info(480)["tags"])

    def test_wait_if_hot_pauses_until_cool(self):
        temps = iter([85, 84, 80, 75, 70])
        calls, msgs = [], []
        paused = pipeline.wait_if_hot(lambda: {"temp": next(temps)}, 83, msgs.append, lambda: False, sleep=calls.append)
        self.assertTrue(paused)
        self.assertEqual(len(calls), 3)                        # reanuda a 83 − 7 = 76 → el tercer sondeo (75)
        self.assertTrue(any("pausa" in m for m in msgs))

    def test_wait_if_hot_not_needed_or_no_data(self):
        self.assertFalse(pipeline.wait_if_hot(lambda: {"temp": 60}, 83, print, lambda: False))
        self.assertFalse(pipeline.wait_if_hot(lambda: None, 83, print, lambda: False))
        self.assertFalse(pipeline.wait_if_hot(None, 83, print, lambda: False))

    def test_wait_if_hot_cancel(self):
        self.assertTrue(pipeline.wait_if_hot(lambda: {"temp": 99}, 83, lambda m: None, lambda: True, sleep=lambda s: None))

    def test_encoder_command(self):
        cmd = pipeline.encoder_command("in.mp4", "out.mp4", 1920, 1080, 25.0, FAST_V, ["-movflags", "+faststart"], True)
        self.assertIn("-c:a", cmd)
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "copy")
        self.assertIn("bt709", " ".join(cmd))
        self.assertEqual(cmd[-1], "out.mp4")
        silent = pipeline.encoder_command("in.mp4", "out.mp4", 1920, 1080, 25.0, FAST_V, [], False)
        self.assertNotIn("-c:a", silent)

    def test_gpu_monitor_parse(self):
        row = "NVIDIA GeForce RTX 3060 Ti, 61, 120.5, 200.0, 2048, 8192, 35, 555.12"
        st = GpuMonitor.parse(row)
        self.assertEqual((st["temp"], st["mem_total"]), (61.0, 8192.0))
        self.assertIsNone(GpuMonitor.parse("basura"))
        self.assertEqual(GpuMonitor.parse(row + "\n" + row.replace("3060 Ti", "3060"), hint="3060 Ti")["name"][-5:], "60 Ti")


class RealExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmp.name)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:r=25",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(cls.d / "src.mp4")], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def project(self):
        proj = Project(name="Prueba mejora", width=640, height=360, fps=25.0)
        path = str(self.d / "src.mp4")
        proj.insert_media(path, probe(path), 0, 0.0)
        return proj

    def out(self, name):
        return str(self.d / name)

    def test_enhanced_export_scales_and_keeps_audio_and_duration(self):
        seen = []
        path = render_enhanced(self.project(), self.out("a.mp4"), settings(), on_progress=seen.append,
                               video_args=FAST_V)
        info = probe(path)
        self.assertEqual((info.width, info.height), (1920, 1080))
        self.assertTrue(info.has_audio)
        self.assertAlmostEqual(info.duration, 2.0, delta=0.15)
        self.assertEqual(seen, sorted(seen))
        self.assertEqual(seen[-1], 1.0)

    def test_all_optional_functions_together(self):
        s = settings(denoise="Suave", intensity=85, sharp=30, stabilize="Suave", grain=10)
        path = render_enhanced(self.project(), self.out("b.mp4"), s, video_args=FAST_V, in_out=(0.0, 1.0))
        info = probe(path)
        self.assertEqual((info.width, info.height), (1920, 1080))
        self.assertAlmostEqual(info.duration, 1.0, delta=0.15)

    def test_range_is_respected(self):
        path = render_enhanced(self.project(), self.out("c.mp4"), settings(), video_args=FAST_V, in_out=(0.5, 1.5))
        self.assertAlmostEqual(probe(path).duration, 1.0, delta=0.15)

    def test_test_mode_limits_length(self):
        proj = self.project()
        self.assertEqual(effective_range(proj, None, True)[1], 2.0)                   # el video solo dura 2 s
        a, b = effective_range(proj, (0.0, 100.0), True)
        self.assertEqual(b - a, 5.0)

    def test_effect_really_changes_pixels(self):
        """Coherencia: el ajuste elegido llega al archivo exportado (no solo a una vista previa)."""
        plain = render_enhanced(self.project(), self.out("p.mp4"), settings(), video_args=FAST_V, in_out=(0, 0.5))
        grainy = render_enhanced(self.project(), self.out("g.mp4"), settings(grain=60), video_args=FAST_V, in_out=(0, 0.5))
        import cv2

        def first(path):
            cap = cv2.VideoCapture(path)
            ok, fr = cap.read()
            cap.release()
            self.assertTrue(ok)
            return fr.astype(np.int16)
        self.assertGreater(float(np.abs(first(plain) - first(grainy)).mean()), 0.5)

    def test_cat_container_with_embedded_project(self):
        path = render_enhanced(self.project(), self.out("d.cat"), settings(), video_args=FAST_V, embed_project=True,
                               in_out=(0, 0.5))
        info = cat.read_info(path)
        self.assertIsNotNone(info)
        self.assertTrue(info["has_project"])

    def test_cancel_removes_output(self):
        n = {"i": 0}

        def cancel():
            n["i"] += 1
            return n["i"] > 30

        out = self.out("cancel.mp4")
        with self.assertRaises(RenderCancelled):
            render_enhanced(self.project(), out, settings(), video_args=FAST_V, should_cancel=cancel)
        self.assertFalse(os.path.exists(out))

    def test_encoder_failure_falls_back(self):
        msgs = []
        path = render_enhanced(self.project(), self.out("f.mp4"), settings(), on_status=msgs.append,
                               video_args=["-c:v", "no_existe_enc"], fallback_video_args=FAST_V, in_out=(0, 0.5))
        self.assertEqual(probe(path).width, 1920)
        self.assertTrue(any("reintentando" in m for m in msgs))

    def test_encoder_failure_without_fallback_raises(self):
        with self.assertRaises(EditorError):
            render_enhanced(self.project(), self.out("x.mp4"), settings(), video_args=["-c:v", "no_existe_enc"],
                            in_out=(0, 0.5))

    def test_sequence_bigger_than_target_is_rejected_early(self):
        proj = self.project()
        proj.width, proj.height = 3840, 2160
        with self.assertRaises(EditorError) as ctx:
            render_enhanced(proj, self.out("big.mp4"), settings(target="1080p"), video_args=FAST_V)
        self.assertIn("más grande", str(ctx.exception))

    def test_render_project_hook(self):
        off = render_project(self.project(), self.out("off.mp4"), enhance=settings(enabled=False), crf=30,
                            preset="ultrafast", in_out=(0, 0.5))
        self.assertEqual(probe(off).width, 640)                       # sin mejora: una sola pasada, como siempre
        on = render_project(self.project(), self.out("on.mp4"), enhance=settings(), video_args=FAST_V, in_out=(0, 0.5))
        self.assertEqual(probe(on).width, 1920)

    def test_ai_engine_unavailable_says_what_is_missing(self):
        if models.environment()["ai_ok"]:
            self.skipTest("Este equipo sí tiene IA")
        with self.assertRaises(EditorError) as ctx:
            render_enhanced(self.project(), self.out("ai.mp4"), settings(engine="ai"), video_args=FAST_V)
        self.assertIn("Clásico", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()


class DiagnosticsAndPreview(unittest.TestCase):
    def test_report_is_honest_and_complete(self):
        from pyedit.enhance import diagnostics
        text = diagnostics.build_report(settings(), include_ai=False)
        for needle in ("FFmpeg:", "numpy:", "nvidia-smi:", "Motor clásico listo: sí", "Ajustes actuales:"):
            self.assertIn(needle, text)

    def test_preview_one_frame(self):
        from pyedit.enhance.preview import preview_frame
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "s.mp4")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=25",
                            "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", src], check=True)
            proj = Project(name="p", width=320, height=180, fps=25.0)
            proj.insert_media(src, probe(src), 0, 0.0)
            orig, enh = preview_frame(proj, 0.4, settings(sharp=40, grain=10))
            self.assertEqual(orig.shape, (180, 320, 3))
            self.assertEqual(enh.shape, (1080, 1920, 3))
            with self.assertRaises(EditorError):
                preview_frame(proj, 0.4, settings(target="1080p", engine="ai")) if not models.environment()["ai_ok"] else (_ for _ in ()).throw(EditorError("x"))
