import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from editor import preview_logic as pv  # noqa: E402
from pyedit.project import Project, TClip  # noqa: E402
from test_effects import make_color  # noqa: E402


class PreviewLogicTest(unittest.TestCase):
    def test_signature_follows_visual_edits_only(self):
        p = Project(width=64, height=36, fps=25)
        p.clips.append(TClip(id="a", kind="video", track=0, start=0, path="a.mp4", src_in=0, src_out=2, src_len=2))
        base = pv.signature(p)
        p.clips.append(TClip(id="au", kind="audio", track=3, start=0, path="a.mp4", src_in=0, src_out=2, src_len=2))
        self.assertEqual(pv.signature(p), base)                       # el audio no invalida la imagen
        self.assertFalse(pv.has_anything_to_preview(p))
        p.fx_edit("a", "add", type="invert")
        self.assertNotEqual(pv.signature(p), base)
        self.assertTrue(pv.has_anything_to_preview(p))
        self.assertNotEqual(pv.signature(p, (0, 1)), pv.signature(p))

    def test_render_preview_creates_playable_file(self):
        d = tempfile.mkdtemp()
        src = os.path.join(d, "c.mp4")
        make_color(src, "0xff0000", w=64, h=36, seconds=2.0)
        p = Project(width=64, height=36, fps=25)
        p.clips.append(TClip(id="a", kind="video", track=0, start=0, path=src, src_in=0, src_out=2, src_len=2))
        p.fx_edit("a", "add", type="invert")
        got = pv.render_preview(p, os.path.join(d, "pv"))
        self.assertTrue(os.path.getsize(got.path) > 0)
        self.assertTrue(got.covers(0.5) and not got.covers(2.5))
        self.assertEqual(got.sig, pv.signature(p))
        again = pv.render_preview(p, os.path.join(d, "pv"), in_out=(0.5, 1.5))
        self.assertEqual((again.start, again.end), (0.5, 1.5))
        self.assertEqual(len(os.listdir(os.path.join(d, "pv"))), 1)


if __name__ == "__main__":
    unittest.main()
