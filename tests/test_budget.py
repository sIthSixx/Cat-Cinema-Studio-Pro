"""Presupuesto del equipo: cada nivel usa lo suyo y siempre deja margen al resto del PC."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import monitor_logic as ml  # noqa: E402
from pyedit import budget  # noqa: E402


class BudgetTest(unittest.TestCase):
    def tearDown(self):
        budget.reset()

    def test_tiers(self):
        self.assertEqual(budget.classify(4096, 4).tier, budget.LIGHT)
        self.assertEqual(budget.classify(16384, 2).tier, budget.LIGHT)
        self.assertEqual(budget.classify(16384, 12).tier, budget.MEDIUM)
        self.assertEqual(budget.classify(32768, 16).tier, budget.STRONG)
        self.assertEqual(budget.classify(0, 0).tier, budget.LIGHT)          # sin datos: prudente

    def test_light_machines_use_less(self):
        light, strong = budget.classify(6144, 4), budget.classify(65536, 32)
        self.assertLess(light.frame_cache_mb, strong.frame_cache_mb)
        self.assertLess(light.lead_frames, strong.lead_frames)
        self.assertLess(light.preview_cap, strong.preview_cap)

    def test_always_leaves_headroom(self):
        for ram, cores in ((2048, 2), (8192, 8), (16384, 12), (65536, 32), (262144, 128)):
            b = budget.classify(ram, cores)
            self.assertLessEqual(b.frame_cache_mb, max(64, ram // 16))
            self.assertLessEqual(b.analysis_threads, max(1, cores // 4))
            self.assertLessEqual(b.ai_threads, max(1, cores // 2))
            self.assertLessEqual(b.analysis_threads, 4)
            self.assertGreaterEqual(b.workers, 1)

    def test_this_machine_is_measured(self):
        self.assertGreater(budget.total_ram_mb(), 0)
        b = budget.current()
        self.assertIn(b.tier, (budget.LIGHT, budget.MEDIUM, budget.STRONG))
        self.assertIn("núcleos", b.summary())

    def test_medium_keeps_the_previous_behaviour(self):
        b = budget.classify(16384, 16)
        self.assertEqual((b.frame_cache_mb, b.lead_frames, b.preview_cap, b.analysis_threads), (256, 24, 1280, 2))

    def test_background_and_export_threads(self):
        light, medium, strong = budget.classify(4096, 4), budget.classify(16384, 16), budget.classify(32768, 16)
        self.assertEqual((light.proxy_threads, medium.proxy_threads, strong.proxy_threads), (2, 8, 8))
        self.assertEqual(light.export_threads, 3)                      # un núcleo libre en los equipos ligeros
        self.assertEqual((medium.export_threads, strong.export_threads), (12, 14))   # nunca el procesador al 100 %

    def test_when_to_offer_proxies(self):
        light, medium, strong = budget.classify(4096, 4), budget.classify(16384, 16), budget.classify(32768, 16)
        self.assertFalse(budget.wants_proxies(light, 1280, 720, 30, "h264"))
        self.assertFalse(budget.wants_proxies(light, 1920, 1080, 30, "h264"))
        self.assertTrue(budget.wants_proxies(light, 1920, 1080, 60, "h264"))
        self.assertTrue(budget.wants_proxies(light, 1920, 1080, 30, "hevc"))
        self.assertTrue(budget.wants_proxies(light, 1080, 1920, 60, "h264"))      # vertical: cuenta el lado corto
        self.assertFalse(budget.wants_proxies(medium, 1920, 1080, 60, "hevc"))
        self.assertTrue(budget.wants_proxies(medium, 3840, 2160, 30, "h264"))
        self.assertTrue(budget.wants_proxies(medium, 2560, 1440, 30, "hevc"))
        self.assertFalse(budget.wants_proxies(strong, 3840, 2160, 60, "hevc"))

    def test_proxy_and_export_commands_use_the_threads(self):
        from pyedit import proxy
        cmd = proxy.build_proxy_command("in.mp4", "out.mp4", 540, threads=4)
        self.assertEqual(cmd.count("-threads"), 2)
        self.assertIn("-filter_threads", cmd)
        self.assertNotIn("-threads", proxy.build_proxy_command("in.mp4", "out.mp4", 540))
        import tempfile
        from pyedit.project import Project, TClip, build_render_command
        p = Project(width=320, height=180)
        p.clips.append(TClip(id="t", kind="text", track=1, start=0.0, src_out=1.0, text="x"))
        with tempfile.TemporaryDirectory() as d:
            budget.reset(budget.classify(4096, 4))
            cmd, _ = build_render_command(p, os.path.join(d, "o.mp4"), d)
            self.assertEqual(cmd[cmd.index("-threads") + 1], "3")
            budget.reset(budget.classify(16384, 16))
            cmd, _ = build_render_command(p, os.path.join(d, "o.mp4"), d)
            self.assertEqual(cmd[cmd.index("-threads") + 1], "12")
            budget.reset()

    def test_requirement_notes_warn_but_never_block(self):
        self.assertEqual(budget.requirement_notes(16384, True), [])
        self.assertEqual(budget.requirement_notes(8192, True), [])
        self.assertEqual(budget.requirement_notes(7950, True), [])          # «8 GB» que Windows ve como 7,8
        low = budget.requirement_notes(4096, True)
        self.assertEqual(len(low), 1)
        self.assertIn("4,0 GB", low[0])
        self.assertIn("al menos 8 GB", low[0])
        gpu = budget.requirement_notes(16384, False)
        self.assertEqual(len(gpu), 1)
        self.assertIn("gráfica dedicada", gpu[0])
        self.assertEqual(len(budget.requirement_notes(6144, False)), 2)
        self.assertEqual(budget.requirement_notes(0, None), [])             # no se sabe: no se avisa

    def test_installed_ram_is_measured(self):
        mb = budget.installed_ram_mb()
        self.assertGreater(mb, 1024)
        self.assertGreaterEqual(mb, budget.total_ram_mb() - 64)             # la instalada nunca es menos que la usable

    def test_preview_width_respects_the_cap(self):
        self.assertEqual(ml.still_width(3000, 1.0), 1280)
        self.assertEqual(ml.still_width(3000, 1.0, 960), 960)
        self.assertEqual(ml.still_width(3000, 0.5, 960), 480)


if __name__ == "__main__":
    unittest.main()
