import unittest

from pyedit import EditorError
from pyedit.project import MAX_TRACKS_PER_KIND, Project, TClip
from editor.controller import Controller


def clip(cid, track, start=0.0, link="", kind="video"):
    return TClip(id=cid, kind=kind, track=track, start=start, src_out=2.0, link=link, path="x.mp4")


class TrackModel(unittest.TestCase):
    def test_add_video_goes_on_top_and_audio_at_bottom(self):
        p = Project()
        v = p.add_track("video")
        a = p.add_track("audio")
        self.assertEqual(p.tracks[v].name, "V4")
        self.assertEqual(p.tracks[a].name, "A4")
        self.assertEqual(p.track_indices("video")[-1], v)        # la última de video se dibuja arriba
        self.assertEqual(p.track_indices("audio")[-1], a)

    def test_limits_and_bad_kind(self):
        p = Project()
        with self.assertRaises(EditorError):
            p.add_track("texto")
        for _ in range(MAX_TRACKS_PER_KIND - 3):
            p.add_track("video")
        with self.assertRaises(EditorError):
            p.add_track("video")

    def test_remove_empty_track_reindexes_and_renames(self):
        p = Project()
        p.clips = [clip("a", 0), clip("b", 2), clip("c", 4, kind="audio")]   # V1, V3, A2
        p.remove_track(1)                                                    # V2 vacía
        self.assertEqual([t.name for t in p.tracks], ["V1", "V2", "A1", "A2", "A3"])
        self.assertEqual({c.id: c.track for c in p.clips}, {"a": 0, "b": 1, "c": 3})

    def test_remove_track_with_clips_needs_force(self):
        p = Project()
        p.clips = [clip("a", 0), clip("b", 0, 3.0)]
        with self.assertRaises(EditorError):
            p.remove_track(0)
        self.assertEqual(len(p.clips), 2)
        self.assertEqual(p.remove_track(0, force=True), 2)
        self.assertEqual(p.clips, [])

    def test_cannot_remove_last_of_a_kind(self):
        p = Project()
        for i in (2, 1):
            p.remove_track(i)
        with self.assertRaises(EditorError):
            p.remove_track(0)
        self.assertEqual(len(p.track_indices("video")), 1)

    def test_linked_partner_loses_link_when_its_pair_is_deleted(self):
        p = Project()
        p.clips = [clip("v", 0, link="L"), clip("a", 3, link="L", kind="audio")]
        p.remove_track(3, force=True)
        self.assertEqual(p.clips[0].link, "")

    def test_custom_names_survive_renumbering(self):
        p = Project()
        p.rename_track(1, "Cámara B")
        p.remove_track(0)
        self.assertEqual(p.tracks[0].name, "Cámara B")
        self.assertEqual(p.tracks[1].name, "V2")
        with self.assertRaises(EditorError):
            p.rename_track(0, "   ")

    def test_serialization_keeps_extra_tracks(self):
        p = Project()
        p.add_track("audio")
        p.rename_track(6, "Música")
        again = Project.from_dict(p.to_dict())
        self.assertEqual([t.name for t in again.tracks][-1], "Música")
        self.assertEqual(len(again.tracks), 7)


class TrackController(unittest.TestCase):
    def test_add_and_undo(self):
        c = Controller()
        n = len(c.project.tracks)
        c.add_track("video")
        self.assertEqual(len(c.project.tracks), n + 1)
        c.undo()
        self.assertEqual(len(c.project.tracks), n)
        c.redo()
        self.assertEqual(len(c.project.tracks), n + 1)

    def test_remove_clears_selection_and_undoes_with_clips(self):
        c = Controller()
        c.project.clips = [clip("a", 0)]
        c.select(["a"])
        self.assertEqual(c.remove_track(0, force=True), 1)
        self.assertEqual(c.selection, set())
        c.undo()
        self.assertEqual(len(c.project.clips), 1)
        self.assertEqual(c.project.tracks[0].name, "V1")

    def test_failed_remove_leaves_everything(self):
        c = Controller()
        c.project.clips = [clip("a", 0)]
        with self.assertRaises(EditorError):
            c.remove_track(0)
        self.assertEqual(len(c.project.clips), 1)


if __name__ == "__main__":
    unittest.main()
