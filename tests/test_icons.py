import unittest
import xml.etree.ElementTree as ET

from editor.icon_data import ICONS, icon_names, svg_for


class IconData(unittest.TestCase):
    def test_all_icons_are_valid_svg(self):
        self.assertGreater(len(ICONS), 30)
        for name in icon_names():
            root = ET.fromstring(svg_for(name, "#f5c400"))
            self.assertTrue(root.tag.endswith("svg"), name)
            self.assertEqual(root.get("viewBox"), "0 0 24 24")

    def test_color_and_stroke_are_substituted(self):
        for name in icon_names():
            s = svg_for(name, "#123456", 2.2)
            self.assertNotIn("{c}", s, name)
            self.assertNotIn("{w}", s, name)
            self.assertIn("#123456", s)

    def test_icons_needed_by_the_interface_exist(self):
        needed = {"play", "pause", "step_back", "step_fwd", "prev_edit", "next_edit", "mark_in", "mark_out",
                  "camera", "fullscreen", "volume", "mute", "more", "list", "grid", "select", "razor", "text",
                  "magnet", "eye", "eye_off", "lock", "unlock", "plus", "minus", "music", "import"}
        self.assertTrue(needed <= set(ICONS), needed - set(ICONS))


if __name__ == "__main__":
    unittest.main()
