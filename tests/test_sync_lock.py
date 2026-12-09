"""Bloqueo de sincronía y pistas de destino por pista (sync lock / targeting)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.controller import Controller  # noqa: E402
from editor.timeline_logic import HEADER_W, TimelineView, track_buttons  # noqa: E402
from pyedit.project import Project, TClip  # noqa: E402


def build():
    p = Project()
    p.clips = [TClip("v1", "video", 0, 0.0, "x.mp4", 0.0, 10.0, 50.0),       # V1: 0-10
               TClip("v1b", "video", 0, 10.0, "x.mp4", 0.0, 5.0, 50.0),      # V1: 10-15
               TClip("a1", "audio", 3, 0.0, "x.mp4", 0.0, 10.0, 50.0),       # A1: 0-10
               TClip("a1b", "audio", 3, 10.0, "x.mp4", 0.0, 5.0, 50.0)]
    return p


class DefaultsTest(unittest.TestCase):
    def test_new_tracks_follow_and_are_targeted(self):
        p = Project()
        self.assertTrue(all(t.sync_lock and t.target for t in p.tracks))

    def test_roundtrip_and_old_files(self):
        p = build()
        p.tracks[3].sync_lock = False
        p.tracks[0].target = False
        q = Project.from_dict(p.to_dict())
        self.assertFalse(q.tracks[3].sync_lock)
        self.assertFalse(q.tracks[0].target)
        data = p.to_dict()
        for t in data["tracks"]:
            t.pop("sync_lock", None)
            t.pop("target", None)
        old = Project.from_dict(data)
        self.assertTrue(all(t.sync_lock and t.target for t in old.tracks))


class ExtractLiftTest(unittest.TestCase):
    def test_default_extract_closes_every_track(self):
        p = build()
        p.extract(2.0, 4.0)
        self.assertEqual(p.clip("v1b").start, 8.0)
        self.assertEqual(p.clip("a1b").start, 8.0)

    def test_extract_leaves_untargeted_unsynced_track_alone(self):
        p = build()
        p.tracks[3].target = False
        p.tracks[3].sync_lock = False
        p.extract(2.0, 4.0)
        self.assertEqual(p.clip("v1b").start, 8.0)
        self.assertEqual((p.clip("a1").start, p.clip("a1").end, p.clip("a1b").start), (0.0, 10.0, 10.0))

    def test_extract_cuts_a_synced_track_even_if_not_targeted(self):
        p = build()
        p.tracks[3].target = False                 # sigue con sincronía: se corta igual
        p.extract(2.0, 4.0)
        self.assertEqual(p.clip("a1b").start, 8.0)

    def test_lift_only_on_targeted_tracks(self):
        p = build()
        p.tracks[3].target = False
        n = p.lift(2.0, 4.0)
        self.assertEqual(n, 1)
        self.assertEqual(p.clip("a1").end, 10.0)                       # el audio ni se partió
        self.assertEqual(len([c for c in p.clips if c.track == 0]), 3)  # V1 quedó con hueco: 0-2, 4-10, 10-15
        self.assertEqual(p.clip("v1b").start, 10.0)

    def test_lift_with_no_targets_does_nothing(self):
        p = build()
        for t in p.tracks:
            t.target = False
        self.assertEqual(p.lift(2.0, 4.0), 0)
        self.assertEqual(len(p.clips), 4)


class RippleAndInsertTest(unittest.TestCase):
    def test_ripple_delete_skips_track_without_sync_lock(self):
        p = build()
        p.tracks[3].sync_lock = False
        p.delete(["v1"], ripple=True)
        self.assertEqual(p.clip("v1b").start, 0.0)
        self.assertEqual(p.clip("a1b").start, 10.0)                   # el audio no se movió

    def test_ripple_delete_always_closes_the_track_that_lost_the_clip(self):
        p = build()
        p.clips = [c for c in p.clips if c.id != "a1"]               # nada del audio estorba en el tramo cerrado
        p.tracks[0].sync_lock = False
        p.delete(["v1"], ripple=True)
        self.assertEqual(p.clip("v1b").start, 0.0)                    # la pista de donde se borró sí cierra
        self.assertEqual(p.clip("a1b").start, 0.0)                    # y las demás con sincronía la acompañan

    def test_close_gap_only_follows_synced_tracks(self):
        p = Project()
        p.clips = [TClip("a", "video", 0, 0.0, "x.mp4", 0.0, 2.0, 50.0), TClip("b", "video", 0, 5.0, "x.mp4", 0.0, 2.0, 50.0),
                   TClip("m", "audio", 3, 5.0, "x.mp4", 0.0, 2.0, 50.0)]
        p.tracks[3].sync_lock = False
        self.assertAlmostEqual(p.close_gap(3.0, 0), 3.0)
        self.assertEqual(p.clip("b").start, 2.0)
        self.assertEqual(p.clip("m").start, 5.0)

    def test_make_gap_moves_synced_and_destination_but_not_the_rest(self):
        p = build()
        p.tracks[3].sync_lock = False
        p.make_gap(5.0, 3.0)
        self.assertEqual(p.clip("v1b").start, 13.0)
        self.assertEqual(p.clip("a1b").start, 10.0)
        q = build()
        q.tracks[3].sync_lock = False
        q.make_gap(5.0, 3.0, dest=[3])                                  # el audio es el destino del insertado: se abre ahí también
        self.assertEqual(q.clip("a1b").start, 13.0)

    def test_locked_track_never_moves(self):
        p = build()
        p.tracks[3].locked = True
        p.extract(2.0, 4.0)
        self.assertEqual(p.clip("a1b").start, 10.0)
        self.assertEqual(p.clip("a1").end, 10.0)


class ControllerAndHeaderTest(unittest.TestCase):
    def test_toggle_flags_with_undo(self):
        c = Controller()
        c.toggle_track(3, "sync_lock")
        c.toggle_track(0, "target")
        self.assertFalse(c.project.tracks[3].sync_lock)
        self.assertFalse(c.project.tracks[0].target)
        c.undo()
        c.undo()
        self.assertTrue(c.project.tracks[3].sync_lock)
        self.assertTrue(c.project.tracks[0].target)
        with self.assertRaises(ValueError):
            c.toggle_track(0, "nope")

    def test_header_buttons_do_not_overlap_and_are_hit(self):
        c = Controller()
        v = TimelineView(c)
        v.width, v.height = 1200, 400
        audio = next(i for i, t in enumerate(c.project.tracks) if t.kind == "audio")
        for track in (0, audio):                                        # video (sin «S») y audio (con «S»)
            names = track_buttons(c.project.tracks[track].kind)
            rects = {b: v.button_rect(track, b) for b in names}
            xs = sorted(r[0] for r in rects.values())
            self.assertTrue(all(b - a >= 22 for a, b in zip(xs, xs[1:])))
            self.assertGreaterEqual(xs[0], 56)                          # sitio para el nombre (se recorta con «…» si es largo)
            self.assertLess(max(r[0] + r[2] for r in rects.values()), HEADER_W)
            for name, (x, y, w, h) in rects.items():
                hit = v.hit(x + 3, y + 3)
                self.assertEqual((hit.kind, hit.button), ("button", name))
        self.assertNotIn("solo", track_buttons("video"))
        self.assertIn("solo", track_buttons("audio"))

    def test_pressing_the_button_toggles_the_flag(self):
        c = Controller()
        v = TimelineView(c)
        v.width, v.height = 1200, 400
        x, y, w, h = v.button_rect(1, "sync_lock")
        v.press(x + 3, y + 3)
        v.release(x + 3, y + 3) if hasattr(v, "release") else None
        self.assertFalse(c.project.tracks[1].sync_lock)

    def test_insert_places_gap_on_destination_track(self):
        c = Controller()
        c.project.tracks[3].sync_lock = False
        c.project.clips = [TClip("a1b", "audio", 3, 10.0, "x.mp4", 0.0, 5.0, 50.0)]
        c.project.make_gap(5.0, 2.0, dest=[3])
        self.assertEqual(c.project.clip("a1b").start, 12.0)


if __name__ == "__main__":
    unittest.main()
