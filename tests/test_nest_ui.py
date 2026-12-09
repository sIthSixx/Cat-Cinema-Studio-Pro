"""La interfaz de anidar y de la capa de ajuste: «‹ Volver» y la ruta de la secuencia, colores y títulos de los clips
nuevos, y que Propiedades, Controles, Cat Color y efectos acepten la capa de ajuste y el clip anidado."""
import unittest

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan este archivo
    raise unittest.SkipTest("PySide6 no está instalado")

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from editor.clip_colors import color_key  # noqa: E402
from editor.controller import Controller  # noqa: E402
from editor.controls_logic import linked_audio_of, rows_for  # noqa: E402
from editor.props_logic import describe_media, props_sections  # noqa: E402
from editor.sync_logic import inspector_fields  # noqa: E402
from editor.theme import THEMES, timeline_palette  # noqa: E402
from editor.timeline_logic import clip_title  # noqa: E402
from editor.timeline_widget import TimelinePanel  # noqa: E402
from pyedit.kinds import ADJUST, NEST, NEST_AUDIO  # noqa: E402
from pyedit.media import MediaCache  # noqa: E402
from pyedit.project import TClip, new_id  # noqa: E402

app = QApplication.instance() or QApplication([])


def clip(track, start, length, kind="video", path="a.mp4", link=""):
    return TClip(id=new_id(), kind=kind, track=track, start=start, path=path, src_in=0.0, src_out=length,
                 src_len=10.0, link=link)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.c = Controller()
        p = self.c.project
        link = new_id()
        self.v = clip(0, 0.0, 4.0, link=link)
        self.a = clip(p.track_indices("audio")[0], 0.0, 4.0, kind="audio", link=link)
        p.clips += [self.v, self.a]
        self.panel = TimelinePanel(self.c, MediaCache(self.tmp.name), THEMES[0])

    def tearDown(self):
        self.panel.deleteLater()
        self.tmp.cleanup()

    def nest(self):
        self.c.select([self.v.id, self.a.id])
        ids = self.c.nest_selection("Escena")
        return [self.c.project.clip(i) for i in ids]


class BackBar(Base):
    def test_back_button_only_inside_a_nest(self):
        self.assertTrue(self.panel.btn_back.isHidden())
        video = next(x for x in self.nest() if x.kind == NEST)
        self.panel.canvas.open_nest(video.id)
        self.assertFalse(self.panel.btn_back.isHidden())
        self.assertIn("Escena", self.panel.lbl_path.text())
        self.panel.btn_back.click()
        self.assertFalse(self.c.in_nest)
        self.assertTrue(self.panel.btn_back.isHidden())

    def test_adjustment_layer_from_the_timeline(self):
        self.panel.canvas.add_adjustment_layer()
        adj = self.c.project.clip(next(iter(self.c.selection)))
        self.assertEqual(adj.kind, ADJUST)
        self.assertGreater(adj.track, self.v.track)


class Looks(Base):
    def test_new_kinds_have_their_own_color_and_title(self):
        pal = timeline_palette(THEMES[0])
        video, audio = sorted(self.nest(), key=lambda x: x.kind)
        for c in (video, audio):
            self.assertIn(color_key(c, self.c.project), pal)
        self.assertEqual(clip_title(video), "Escena")
        self.assertEqual(clip_title(audio), "Escena · Audio")
        adj = TClip(id="x", kind=ADJUST, track=1, start=0.0, src_out=1.0)
        self.assertEqual(color_key(adj), ADJUST)
        self.assertEqual(clip_title(adj), "Capa de ajuste")
        self.assertIn("ajuste", describe_media(ADJUST, ""))


class Panels(Base):
    def test_inspector_offers_transform_and_sound(self):
        video, audio = sorted(self.nest(), key=lambda x: x.kind)
        self.assertEqual(props_sections(NEST, has_audio=True)[0].key, "transform")
        self.assertIn("audio", [s.key for s in props_sections(NEST, has_audio=True)])
        self.assertEqual(props_sections(ADJUST)[0].key, "transform")
        self.assertIn("audio", [s.key for s in props_sections(NEST_AUDIO)])
        self.assertIn("duration", inspector_fields(ADJUST))
        self.assertIs(linked_audio_of(self.c.project, video), audio)
        keys = [r.key for r, _ in rows_for(video, audio)]
        self.assertIn("scale", keys)
        self.assertIn("volume", keys)

    def test_adjustment_duration_can_be_changed(self):
        self.c.playhead = 0.0
        adj = self.c.add_adjustment_layer()
        self.c.set_props(adj, duration=2.5)
        self.assertAlmostEqual(self.c.project.clip(adj).duration, 2.5)

    def test_color_panel_works_on_an_adjustment_layer(self):
        from editor.color_panel import ColorPanel
        adj = self.c.add_adjustment_layer()
        panel = ColorPanel(self.c, cache_dir=self.tmp.name)
        try:
            self.assertEqual(panel.target().id, adj)
        finally:
            panel.deleteLater()


if __name__ == "__main__":
    unittest.main()
