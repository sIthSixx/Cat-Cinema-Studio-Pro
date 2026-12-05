import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import mixer_logic as ml  # noqa: E402
from pyedit.project import Project, TClip  # noqa: E402


class FaderTest(unittest.TestCase):
    def test_roundtrip_and_unity(self):
        self.assertEqual(ml.fader_to_gain(0), 0.0)
        for g in (0.1, 0.5, 1.0, 1.5, 1.99):
            self.assertAlmostEqual(ml.fader_to_gain(ml.gain_to_fader(g)), g, delta=g * 0.02)
        self.assertEqual(ml.gain_to_fader(0.0), 0)
        self.assertEqual(ml.db_text(1.0), "+0.0 dB")
        self.assertEqual(ml.db_text(0.0), "−∞ dB")
        self.assertEqual(ml.meter_fraction(0.0), 0.0)
        self.assertGreater(ml.meter_fraction(1.0), ml.meter_fraction(0.5))
        self.assertLessEqual(ml.meter_fraction(10.0), 1.0)


class LevelsTest(unittest.TestCase):
    def proj(self):
        p = Project(width=64, height=36, fps=25)
        p.clips += [TClip(id="a", kind="audio", track=3, start=1, path="a.wav", src_in=0, src_out=4, src_len=4),
                    TClip(id="b", kind="audio", track=4, start=0, path="b.wav", src_in=0, src_out=4, src_len=4)]
        return p

    def peaks(self, path):
        return {"a.wav": [0.5] * 80, "b.wav": [0.2] * 80}[path]

    def test_levels_follow_volume_fader_pan_mute_and_solo(self):
        p = self.proj()
        tracks, master = ml.levels_at(p, self.peaks, 2.0)
        self.assertAlmostEqual(tracks[3][0], 0.5)
        self.assertAlmostEqual(master[0], 0.7)
        p.tracks[3].volume = 0.5
        p.tracks[3].pan = 1.0                                    # todo a la derecha
        tracks, master = ml.levels_at(p, self.peaks, 2.0)
        self.assertAlmostEqual(tracks[3][0], 0.0)
        self.assertAlmostEqual(tracks[3][1], 0.25)                # 0,5 de pico × 0,5 del fader × 1,0 del panorama
        p.master_volume = 0.5
        _t, master = ml.levels_at(p, self.peaks, 2.0)
        self.assertAlmostEqual(master[1], (0.25 + 0.2) * 0.5)
        p.tracks[3].enabled = False
        tracks, _m = ml.levels_at(p, self.peaks, 2.0)
        self.assertNotIn(3, tracks)
        p.tracks[3].enabled = True
        p.tracks[4].solo = True
        tracks, _m = ml.levels_at(p, self.peaks, 2.0)
        self.assertEqual(set(tracks), {4})
        self.assertEqual(ml.levels_at(p, self.peaks, 9.0)[0], {})
        self.assertEqual(ml.levels_at(p, lambda path: None, 2.0)[1], (0.0, 0.0))

    def test_fades_and_volume_scale_the_level(self):
        p = self.proj()
        c = p.clip("a")
        c.volume = 2.0
        self.assertAlmostEqual(ml.levels_at(p, self.peaks, 2.0)[0][3][0], 1.0)
        c.volume, c.fade_in = 1.0, 2.0
        self.assertAlmostEqual(ml.levels_at(p, self.peaks, 2.0)[0][3][0], 0.25)       # mitad del fundido


class PeakHoldTest(unittest.TestCase):
    def test_hold_then_fall(self):
        h = ml.PeakHold(fall_per_tick=0.1, hold_ticks=2)
        self.assertEqual(h.update(0.8), (0.8, 0.8))
        v, pk = h.update(0.0)
        self.assertAlmostEqual(v, 0.7)
        self.assertEqual(pk, 0.8)
        h.update(0.0)
        h.update(0.0)
        self.assertLess(h.update(0.0)[1], 0.8)


if __name__ == "__main__":
    unittest.main()
