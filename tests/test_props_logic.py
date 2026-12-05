"""Reparto del panel Propiedades en secciones (FilmCraft: Transformar / Audio / velocidad)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import controls_logic as cl  # noqa: E402
from editor.props_logic import SectionMemory, props_sections  # noqa: E402
from editor.sync_logic import inspector_fields  # noqa: E402


def keys(sections):
    return [s.key for s in sections]


class SectionsTest(unittest.TestCase):
    def test_video_has_clip_and_transform_in_filmcraft_order(self):
        s = props_sections("video")
        self.assertEqual(keys(s), ["clip", "transform"])
        self.assertEqual(s[1].rows, ("pos", "anchor", "scale", "rotation", "opacity"))
        self.assertEqual(s[0].fields, ("name", "speed", "fade_in", "fade_out"))

    def test_non_uniform_scale_adds_width_row(self):
        self.assertIn("scale_w", props_sections("video", uniform=False)[1].rows)
        self.assertNotIn("scale_w", props_sections("video", uniform=True)[1].rows)

    def test_video_with_linked_audio_gets_audio_section(self):
        self.assertEqual(keys(props_sections("video", has_audio=True)), ["clip", "transform", "audio"])
        self.assertEqual(props_sections("video", has_audio=True)[2].rows, ("volume",))

    def test_audio_text_image(self):
        self.assertEqual(keys(props_sections("audio")), ["clip", "audio"])
        t = props_sections("text")
        self.assertEqual(keys(t), ["clip", "text"])
        self.assertEqual(t[1].fields, ("text", "size", "color", "position", "box"))
        self.assertEqual(keys(props_sections("image")), ["clip", "transform"])

    def test_every_field_and_row_exists(self):
        for kind in ("video", "audio", "image", "text"):
            allowed = set(inspector_fields(kind)) - {"opacity", "volume"}
            shown = {f for s in props_sections(kind, False, True) for f in s.fields}
            self.assertEqual(shown, allowed)                       # nada del Inspector se pierde
            for s in props_sections(kind, False, True):
                for r in s.rows:
                    self.assertIn(r, cl.ROW_DEFS)


class MemoryTest(unittest.TestCase):
    def test_open_by_default_and_persist(self):
        m = SectionMemory()
        self.assertTrue(m.is_open("clip"))
        self.assertTrue(m.set_open("clip", False))
        self.assertFalse(m.set_open("clip", False))
        self.assertEqual(SectionMemory(m.to_list()).is_open("clip"), False)
        self.assertTrue(m.set_open("clip", True))
        self.assertEqual(m.to_list(), [])


if __name__ == "__main__":
    unittest.main()
