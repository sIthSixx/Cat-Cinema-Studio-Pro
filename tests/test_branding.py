import os
import unittest

from editor import branding


class Branding(unittest.TestCase):
    def test_assets_exist(self):
        for name in ("logo.png", "icon.png", "icon.ico", "splash.png"):
            self.assertTrue(branding.asset_path(name), name)

    def test_missing_asset_is_none(self):
        self.assertIsNone(branding.asset_path("no_existe.png"))

    def test_splash_is_png_with_sane_size(self):
        path = branding.asset_path("splash.png")
        with open(path, "rb") as fh:
            head = fh.read(24)
        self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n")
        width, height = int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
        self.assertGreaterEqual(width, 600)
        self.assertGreaterEqual(height, 300)

    def test_credits_mention_vibe_code_lab(self):
        self.assertIn("César", branding.CREDITS)
        self.assertIn("GPL", branding.COPYRIGHT)
        self.assertEqual(branding.LICENSE, "GPL-3.0-or-later")
        self.assertEqual(branding.BRAND, "Vibe Code Lab")
        self.assertNotIn("Vibe Code Lab", branding.CREDITS)               # la marca no figura como dueña ni desarrolladora
        self.assertNotIn("Bytecode", branding.CREDITS + branding.COPYRIGHT)
        self.assertTrue(branding.window_icon_path().endswith((".ico", ".png")))


if __name__ == "__main__":
    unittest.main()
