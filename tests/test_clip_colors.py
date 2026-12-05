import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import theme  # noqa: E402
from editor.clip_colors import color_key  # noqa: E402
from editor.studio_state import THEMES  # noqa: E402
from pyedit import Project  # noqa: E402
from pyedit.project import TClip  # noqa: E402


def clip(kind, path="", link="", track=0):
    return TClip("x" + kind + path + link, kind, track, 0.0, path, 0.0, 1.0, 1.0, link=link)


class ClipColors(unittest.TestCase):
    def test_each_kind(self):
        p = Project()
        self.assertEqual(color_key(clip("video", "a.mp4"), p), "video")
        self.assertEqual(color_key(clip("image", "a.png"), p), "image")
        self.assertEqual(color_key(clip("text"), p), "textclip")
        self.assertEqual(color_key(clip("audio", "voz.wav"), p), "audio_wav")
        self.assertEqual(color_key(clip("audio", "musica.MP3"), p), "audio_mp3")
        self.assertEqual(color_key(clip("audio", "a.flac"), p), "audio_other")
        self.assertEqual(color_key(clip("audio", "a.xyz"), p), "audio")

    def test_audio_of_an_mp4_differs_from_loose_audio(self):
        p = Project()
        v, a = clip("video", "a.mp4", "L"), clip("audio", "a.mp4", "L", track=3)
        p.clips = [v, a]
        self.assertEqual(color_key(a, p), "audio_linked")
        loose = clip("audio", "a.mp4", "", track=3)
        self.assertEqual(color_key(loose, p), "audio")

    def test_unlinked_pair_falls_back_to_plain_audio(self):
        p = Project()
        a = clip("audio", "a.mp4", "L", track=3)                  # su video ya no existe
        p.clips = [a]
        self.assertEqual(color_key(a, p), "audio")

    def test_every_key_exists_in_every_theme_and_cyber_variants_differ(self):
        keys = {"video", "audio", "audio_linked", "audio_wav", "audio_mp3", "audio_other", "image", "textclip"}
        for name in THEMES:
            self.assertTrue(keys <= set(theme.timeline_palette(name)), name)
        pal = theme.timeline_palette("Negro Cyber")
        reds = {pal[k] for k in ("audio", "audio_linked", "audio_wav", "audio_mp3", "audio_other")}
        self.assertEqual(len(reds), 5)                            # todas distinguibles
        self.assertEqual(pal["video"], "#f5c400")
        v1 = theme.timeline_palette("Gris Profesional")
        self.assertEqual(len({v1[k] for k in ("audio", "audio_linked", "audio_wav")}), 1)   # la v1 conserva su look


class ClipLabels(unittest.TestCase):
    def setUp(self):
        from editor.controller import Controller
        self.c = Controller()
        self.c.project.clips.append(clip("video", "a.mp4"))
        self.c.project.clips.append(clip("video", "b.mp4", track=0))
        self.a, self.b = [k.id for k in self.c.project.clips]

    def test_label_applies_to_selection_and_undoes(self):
        self.c.select([self.a])
        self.assertEqual(self.c.set_label("rojo"), 1)
        self.assertEqual(self.c.project.clip(self.a).label, "rojo")
        self.assertEqual(self.c.project.clip(self.b).label, "")
        self.c.undo()
        self.assertEqual(self.c.project.clip(self.a).label, "")

    def test_remove_and_validate(self):
        self.c.select([self.a, self.b])
        self.c.set_label("verde")
        self.assertEqual(self.c.set_label(""), 2)
        with self.assertRaises(KeyError):
            self.c.set_label("fucsia")

    def test_label_survives_save_and_reload(self):
        self.c.set_label("cian", [self.a])
        d = self.c.project.to_dict()
        q = Project.from_dict(d)
        self.assertEqual(q.clip(self.a).label, "cian")


if __name__ == "__main__":
    unittest.main()
