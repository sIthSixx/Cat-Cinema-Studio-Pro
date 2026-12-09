"""Reparto del panel Propiedades en secciones (Transformar / Audio / velocidad)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import controls_logic as cl  # noqa: E402
from editor.props_logic import SectionMemory, engine_fields, props_sections  # noqa: E402
from editor.sync_logic import inspector_fields  # noqa: E402


def keys(sections):
    return [s.key for s in sections]


class SectionsTest(unittest.TestCase):
    def test_video_has_transform_first(self):
        s = props_sections("video")
        self.assertEqual(keys(s), ["transform", "clip"])                # Transformar siempre arriba
        self.assertEqual(s[0].rows, ("pos", "anchor", "scale", "rotation", "opacity"))
        self.assertEqual(s[1].fields, ("name", "speed", "fade_in", "fade_out"))

    def test_non_uniform_scale_adds_width_row(self):
        self.assertIn("scale_w", props_sections("video", uniform=False)[0].rows)
        self.assertNotIn("scale_w", props_sections("video", uniform=True)[0].rows)

    def test_video_with_linked_audio_gets_audio_section(self):
        self.assertEqual(keys(props_sections("video", has_audio=True)), ["transform", "audio", "clip"])
        self.assertEqual(props_sections("video", has_audio=True)[1].rows, ("volume",))

    def test_audio_text_image(self):
        self.assertEqual(keys(props_sections("audio")), ["audio", "clip"])  # en un audio, su volumen primero
        t = props_sections("text")
        self.assertEqual(keys(t), ["transform", "text", "clip"])
        self.assertEqual(t[0].rows, ("pos", "scale", "opacity"))
        self.assertEqual(t[1].fields, ("text", "font", "style", "size", "color", "position", "box"))
        self.assertEqual(keys(props_sections("image")), ["transform", "clip"])

    def test_media_description_says_the_real_format(self):
        from types import SimpleNamespace as NS
        from editor.props_logic import describe_media
        vid = NS(width=1920, height=1080, fps=30.0, vcodec="h264", acodec="aac", sample_rate=48000, channels=2)
        self.assertEqual(describe_media("video", "C:/x/toma.mp4", vid), "Video MP4 · H.264 · 1920×1080 · 30 fps")
        # el audio de un video se nombra por su códec, no por el .mp4
        self.assertEqual(describe_media("audio", "C:/x/toma.mp4", vid), "Audio AAC · 48 kHz · Estéreo")
        wav = NS(width=0, height=0, fps=0.0, vcodec="", acodec="pcm_s16le", sample_rate=44100, channels=1)
        self.assertEqual(describe_media("audio", "C:/x/voz.wav", wav), "Audio WAV · PCM 16 bits · 44.1 kHz · Mono")
        mp3 = NS(width=0, height=0, fps=0.0, vcodec="", acodec="mp3", sample_rate=48000, channels=2)
        self.assertEqual(describe_media("audio", "C:/x/musica.mp3", mp3), "Audio MP3 · 48 kHz · Estéreo")
        self.assertEqual(describe_media("image", "C:/x/foto.png", NS(width=320, height=180)), "Imagen PNG · 320×180")
        self.assertEqual(describe_media("text", "", None), "Texto")

    def test_every_field_and_row_exists(self):
        for kind in ("video", "audio", "image", "text"):
            allowed = set(inspector_fields(kind)) - {"opacity", "volume"}
            shown = engine_fields(f for s in props_sections(kind, False, True) for f in s.fields)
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
