"""Pestaña «Herramientas del clip»: cada herramienta con su estado y sus controles reales, conectados al proyecto."""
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

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox  # noqa: E402

from editor.clip_tools_panel import ClipToolsPanel  # noqa: E402
from editor.command_api import CommandAPI  # noqa: E402
from editor.controller import Controller  # noqa: E402
from editor.fx_controls import FxControls  # noqa: E402
from editor.studio_state import Settings  # noqa: E402
from pyedit import motion  # noqa: E402

app = QApplication.instance() or QApplication([])
KEYS = ("scratch", "follow", "stabilize", "reframe", "fill", "eyedropper", "color", "speed", "freeze", "subtitles",
        "easycap", "clear_fx", "clear_trans", "toggle", "track")


class ClipToolsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.c = Controller()
        self.calls = []
        actions = {k: (lambda k=k: self.calls.append(k)) for k in KEYS}
        actions["link"] = lambda ids, clip_id, track_id: self.calls.append(("link", tuple(ids), clip_id, track_id))
        self.settings = Settings(os.path.join(self.tmp.name, "settings.json"))
        self.fx = FxControls(self.c)
        self.panel = ClipToolsPanel(self.c, self.fx, actions, self.settings, QCheckBox())
        self.panel.resize(400, 1600)
        self.panel.show()
        img = QImage(64, 36, QImage.Format.Format_RGB32)
        img.fill(0x20C040)
        path = os.path.join(self.tmp.name, "verde.png")
        img.save(path)
        CommandAPI(self.c).call("insert_clip", {"path": path, "start": 0})
        self.clip = next(x for x in self.c.project.clips if x.kind == "image")
        self.c.select([self.clip.id])
        app.processEvents()

    def tearDown(self):
        self.panel.close()
        self.tmp.cleanup()

    def test_nothing_selected_shows_only_the_hint(self):
        self.c.select([])
        self.assertFalse(self.panel.hint.isHidden())
        self.assertTrue(all(card.isHidden() for card in self.panel.cards))

    def test_effect_controls_appear_when_the_clip_has_the_effect(self):
        self.assertTrue(self.panel.scratch_fx.isHidden())
        self.assertEqual(self.panel.scratch.state.text(), "Sin máscara")
        fx_id = self.fx.editor.add(self.clip.id, "chroma_key", {"color": "#00ff00"})
        self.assertFalse(self.panel.chroma_fx.isHidden())
        self.assertEqual(self.panel.chroma.state.text(), "Aplicado")
        card = self.panel.chroma_fx.card
        card.widgets["similarity"].committed.emit(0.3)                  # el control edita el efecto de verdad
        entry = next(e for e in self.c.project.clip(self.clip.id).effects if e["id"] == fx_id)
        self.assertAlmostEqual(entry["p"]["similarity"], 0.3)

    def test_settings_are_remembered(self):
        self.panel.btn_smooth.click()
        self.panel.pace["calm"].click()
        self.assertGreater(self.settings.get("stab_smooth"), 0)
        self.assertEqual(self.settings.get("reframe_pace"), "calm")
        self.panel.btn_locked.click()
        self.assertEqual(self.settings.get("stab_smooth"), 0.0)
        self.assertFalse(self.panel.smooth.isEnabled())

    def test_buttons_call_their_action_and_motion_can_be_cleared(self):
        self.panel.btn_scratch.click()
        self.assertEqual(self.calls, ["scratch"])
        self.assertFalse(self.panel.btn_unfollow.isEnabled())

        def op(project):
            c = project.clip(self.clip.id)
            motion.add_key(c, "pos_x", 0.0, 0.0, "linear")
            motion.add_key(c, "pos_x", 1.0, 0.2, "linear")

        self.c.edit_motion(op)
        self.assertTrue(self.panel.btn_unfollow.isEnabled())
        self.assertIn("2 keyframes", self.panel.follow.state.text())
        self.panel.btn_unfollow.click()
        self.assertFalse(motion.is_animated(self.c.project.clip(self.clip.id), "pos_x"))


if __name__ == "__main__":
    unittest.main()
