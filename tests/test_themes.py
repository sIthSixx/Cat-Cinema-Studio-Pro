"""Temas: se conservan los de la v1 y el nuevo Negro Cyber (sin importar Qt)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import theme  # noqa: E402
from editor.studio_state import THEMES, Settings  # noqa: E402


class Themes(unittest.TestCase):
    def test_v1_themes_still_exist(self):
        self.assertIn("Gris Profesional", THEMES)
        self.assertIn("OLED Absoluto", THEMES)
        self.assertEqual(THEMES[0], "Negro Cyber")                         # el nuevo es el predeterminado

    def test_v1_palettes_keep_their_look(self):
        gris = theme.timeline_palette("Gris Profesional")
        self.assertEqual(gris["bg"], "#1b1b1b")
        self.assertEqual(gris["video"], "#5877b8")
        self.assertIn("#2d8ceb", theme.build_stylesheet("Gris Profesional"))
        self.assertIn("#000000", theme.build_stylesheet("OLED Absoluto"))

    def test_new_theme_is_yellow_with_red_audio(self):
        pal = theme.timeline_palette("Negro Cyber")
        self.assertEqual(pal["video"], "#f5c400")
        self.assertEqual(pal["audio"], "#ff2d55")
        self.assertNotIn("#2d8ceb", theme.build_stylesheet("Negro Cyber"))

    def test_every_theme_has_every_key(self):
        keys = set(theme.timeline_palette(THEMES[0]))
        for name in THEMES:
            self.assertEqual(set(theme.timeline_palette(name)), keys, name)
            self.assertNotIn("@", theme.build_stylesheet(name), name)       # ningún marcador sin sustituir
            self.assertEqual(set(theme.accent_colors(name)), {"accent", "accent_hi", "on_accent"})

    def test_saved_v1_theme_name_is_still_valid(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            s = Settings(path)
            s.update({"theme": "Gris Profesional"})
            s.save()
            self.assertEqual(Settings(path).get("theme"), "Gris Profesional")

    def test_beta00_settings_move_to_new_theme_once(self):
        import tempfile, os
        from editor.studio_state import write_json_atomic
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            write_json_atomic(path, {"theme": "Gris Profesional", "default_volume": 0.5})       # sin ui_version: viene de la beta 0.0
            s = Settings(path)
            self.assertEqual(s.get("theme"), "Negro Cyber")
            self.assertAlmostEqual(s.volume(), 0.5)                                            # lo demás se conserva
            s.update({"theme": "Gris Profesional"})
            s.save()
            self.assertEqual(Settings(path).get("theme"), "Gris Profesional")                 # y después se respeta su elección


if __name__ == "__main__":
    unittest.main()
