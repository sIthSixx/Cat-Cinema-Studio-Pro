import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit.project import Project, TClip  # noqa: E402


def build(ripple=True):
    p = Project(ripple_markers=ripple)
    p.clips = [TClip("a", "video", 0, 0.0, "x.mp4", 0.0, 4.0, 50.0), TClip("b", "video", 0, 4.0, "x.mp4", 0.0, 4.0, 50.0),
               TClip("m", "audio", 3, 0.0, "m.wav", 0.0, 8.0, 50.0)]           # una música larga en otra pista
    for t in (1.0, 5.0, 7.0):
        p.add_marker(t, f"m{t:g}")
    return p


class MarkerRippleTest(unittest.TestCase):
    def test_extract_moves_later_markers_and_drops_removed_ones(self):
        p = build()
        p.extract(0.5, 2.0)
        self.assertEqual([m["t"] for m in p.markers], [3.5, 5.5])               # el de 1,0 cayó dentro del tramo quitado
        q = build(ripple=False)
        q.extract(0.5, 2.0)
        self.assertEqual([m["t"] for m in q.markers], [1.0, 5.0, 7.0])

    def test_ripple_delete_closes_on_every_track_and_moves_markers(self):
        p = build()
        p.delete(["a"], ripple=True)
        self.assertEqual(p.clip("b").start, 0.0)
        self.assertEqual([m["t"] for m in p.markers], [1.0, 3.0])
        self.assertEqual(p.clip("m").start, 0.0)                                # la música no tiene nada que cerrar: se queda

    def test_ripple_delete_stops_when_another_track_is_in_the_way(self):
        p = build()
        p.clips.append(TClip("x", "video", 1, 3.0, "y.mp4", 0.0, 3.0, 50.0))     # otra pista: no impide que b se acerque
        p.delete(["a"], ripple=True)
        self.assertEqual(p.clip("b").start, 0.0)
        self.assertFalse(any(c.end > n.start + 1e-6 for c in p.clips for n in p.clips if c is not n and c.track == n.track and c.start < n.start))

    def test_insert_gap_and_kinds(self):
        p = build()
        p.make_gap(2.0, 3.0)
        self.assertEqual([m["t"] for m in p.markers], [1.0, 8.0, 10.0])
        m = p.add_marker(0.5, "cap", kind="chapter", dur=2.0)
        self.assertEqual((m["kind"], m["dur"]), ("chapter", 2.0))
        p.update_marker(0.5, kind="nope")
        self.assertEqual(p.markers[0]["kind"], "chapter")

    def test_flag_roundtrips_through_save(self):
        p = build()
        q = Project.from_dict(p.to_dict())
        self.assertTrue(q.ripple_markers)


if __name__ == "__main__":
    unittest.main()
