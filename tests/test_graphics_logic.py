import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import graphics_logic as gl  # noqa: E402
from editor.controller import Controller  # noqa: E402
from pyedit.core import _POS  # noqa: E402


class GraphicsTest(unittest.TestCase):
    def test_templates_are_valid_and_create_real_text_clips(self):
        for t in gl.TEMPLATES:
            self.assertIn(t["position"], _POS)
        c = Controller()
        c.set_playhead(2.0)
        cid = gl.add_template(c, "tercio")
        clip = c.project.clip(cid)
        self.assertEqual((clip.kind, clip.position, clip.box, clip.start), ("text", "bottom-left", True, 2.0))
        self.assertAlmostEqual(clip.duration, 5.0)
        self.assertEqual(set(c.selection), {cid})
        c.undo()
        self.assertIsNone(c.project.clip(cid))
        self.assertIsNone(gl.add_template(c, "no-existe"))


if __name__ == "__main__":
    unittest.main()
