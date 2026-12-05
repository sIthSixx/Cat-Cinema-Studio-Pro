import os
import tempfile
import unittest

from pyedit import probe
from pyedit.testmedia import make_bars_and_tone


class BarsTest(unittest.TestCase):
    def test_bars_and_tone(self):
        with tempfile.TemporaryDirectory() as d:
            p = make_bars_and_tone(os.path.join(d, "sub", "barras.mp4"), 2, 640, 360, 25)
            info = probe(p)
            self.assertEqual((info.width, info.height), (640, 360))
            self.assertTrue(info.has_audio)
            self.assertAlmostEqual(info.duration, 2.0, delta=0.2)


if __name__ == "__main__":
    unittest.main()
