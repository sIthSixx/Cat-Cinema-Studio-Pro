"""Temas: se conservan los de la v1 y el nuevo Black Cat Cinema (sin importar Qt)."""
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
        self.assertEqual(THEMES[0], "Black Cat Cinema")                         # el nuevo es el predeterminado

    def test_three_backgrounds_one_identity(self):
        self.assertEqual(theme.timeline_palette("Gris Profesional")["bg"], "#1a191d")
        self.assertIn("#000000", theme.build_stylesheet("OLED Absoluto"))
        for name in THEMES:                                           # morado y rojo en los tres; nada de azul ni amarillo
            css = theme.build_stylesheet(name)
            self.assertIn("#9b6bff", css)
            self.assertIn("#e8233f", css)
            for old in ("#2d8ceb", "#f5c400", "#facc15"):
                self.assertNotIn(old, css, name)

    def test_clips_purple_video_and_red_audio(self):
        pal = theme.timeline_palette("Black Cat Cinema")
        self.assertEqual(pal["video"], "#6c4bdc")
        self.assertEqual(pal["audio"], "#b8233c")
        self.assertNotEqual(pal["playhead"], pal["video"])                 # el cabezal destaca sobre los clips

    def test_check_mark_is_optional(self):
        self.assertNotIn("url(", theme.build_stylesheet("Black Cat Cinema"))
        self.assertIn("url(C:/x/check.svg)", theme.build_stylesheet("Black Cat Cinema", "C:" + chr(92) + "x" + chr(92) + "check.svg"))
        css = theme.build_stylesheet("Black Cat Cinema", "C:" + chr(92) + "x" + chr(92) + "check.svg")
        self.assertIn("url(C:/x/down.svg)", css)                         # flechas de desplegables y números
        self.assertIn("url(C:/x/up.svg)", css)
        self.assertEqual(set(theme.ui_svgs()), {"check.svg", "down.svg", "up.svg"})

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
            self.assertEqual(s.get("theme"), "Black Cat Cinema")
            self.assertAlmostEqual(s.volume(), 0.5)                                            # lo demás se conserva
            s.update({"theme": "Gris Profesional"})
            s.save()
            self.assertEqual(Settings(path).get("theme"), "Gris Profesional")                 # y después se respeta su elección


if __name__ == "__main__":
    unittest.main()
