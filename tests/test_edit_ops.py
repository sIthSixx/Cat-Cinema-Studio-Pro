"""Operaciones de edición estilo Premiere (sin FFmpeg ni Qt)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.controller import Controller  # noqa: E402
from pyedit import Project  # noqa: E402
from pyedit.project import TClip, build_render_command  # noqa: E402


def vclip(cid, start, src_in, src_out, track=0, link="", kind="video", path="a.mp4", src_len=20.0):
    return TClip(cid, kind, track, start, path, src_in, src_out, src_len, link=link, name=cid)


def spans(project, track):
    return [(c.id, round(c.start, 3), round(c.end, 3), round(c.src_in, 3)) for c in project.clips_on(track)]


class Base(unittest.TestCase):
    def setUp(self):
        self.c = Controller(Project(width=640, height=360, fps=30))
        p = self.c.project
        # V1: A [0,4) src 0-4  |  B [4,8) src 5-9 ; A1: linked audio of A [0,4)
        p.clips = [vclip("A", 0, 0, 4, link="L"), vclip("B", 4, 5, 9, path="b.mp4"),
                   vclip("a", 0, 0, 4, track=3, kind="audio", link="L")]


class LiftExtractTests(Base):
    def test_lift_leaves_gap(self):
        self.c.set_seq_in(2.0)
        self.c.set_seq_out(6.0)
        self.assertGreater(self.c.lift_range(), 0)
        v = [s for s in spans(self.c.project, 0)]
        self.assertEqual([(s[1], s[2]) for s in v], [(0.0, 2.0), (6.0, 8.0)])
        self.assertAlmostEqual(v[1][3], 7.0)                 # B ahora empieza en su segundo 7 del archivo
        self.assertEqual([(s[1], s[2]) for s in spans(self.c.project, 3)], [(0.0, 2.0)])

    def test_extract_closes_gap_on_all_tracks(self):
        self.c.set_seq_in(2.0)
        self.c.set_seq_out(6.0)
        self.c.extract_range()
        v = spans(self.c.project, 0)
        self.assertEqual([(s[1], s[2]) for s in v], [(0.0, 2.0), (2.0, 4.0)])
        self.assertAlmostEqual(self.c.project.duration, 4.0)

    def test_without_range_does_nothing(self):
        self.assertEqual(self.c.lift_range(), 0)
        self.assertEqual(self.c.extract_range(), 0)
        self.assertEqual(len(self.c.project.clips), 3)

    def test_locked_track_is_untouched(self):
        self.c.project.tracks[3].locked = True
        self.c.set_seq_in(1.0)
        self.c.set_seq_out(3.0)
        self.c.extract_range()
        self.assertEqual([(s[1], s[2]) for s in spans(self.c.project, 3)], [(0.0, 4.0)])

    def test_single_undo(self):
        before = self.c.snapshot()
        self.c.set_seq_in(2.0)
        self.c.set_seq_out(6.0)
        marked = self.c.snapshot()
        self.c.extract_range()
        self.c.undo()
        self.assertEqual(self.c.snapshot(), marked)
        self.assertNotEqual(marked, before)


class RippleTrimTests(Base):
    def test_previous(self):
        self.c.set_playhead(1.0)
        self.assertGreater(self.c.ripple_trim_previous(), 0)
        v = spans(self.c.project, 0)
        self.assertEqual(v[0], ("A", 0.0, 3.0, 1.0))
        self.assertEqual(v[1][1:3], (3.0, 7.0))               # B se acercó 1 s
        a = spans(self.c.project, 3)
        self.assertEqual(a[0][1:3], (0.0, 3.0))

    def test_next(self):
        self.c.set_playhead(3.0)
        self.c.ripple_trim_next()
        v = spans(self.c.project, 0)
        self.assertEqual(v[0][1:3], (0.0, 3.0))
        self.assertEqual(v[1][1:3], (3.0, 7.0))

    def test_playhead_on_a_cut_or_outside_does_nothing(self):
        for t in (0.0, 4.0, 20.0):
            self.c.set_playhead(t)
            self.assertEqual(self.c.ripple_trim_previous(), 0)
            self.assertEqual(self.c.ripple_trim_next(), 0)

    def test_speed_is_respected(self):
        self.c.project.clip("B").speed = 2.0                  # B dura 2 s en la secuencia: [4,6)
        self.c.set_playhead(5.0)
        self.c.ripple_trim_next()
        b = self.c.project.clip("B")
        self.assertAlmostEqual(b.end, 5.0)
        self.assertAlmostEqual(b.src_out, 7.0)                # 1 s de secuencia = 2 s de archivo


class ExtendEditTests(Base):
    def test_extend_end_to_playhead(self):
        self.c.select(["B"])
        self.c.set_playhead(8.5)
        self.assertTrue(self.c.extend_edit())
        self.assertAlmostEqual(self.c.project.clip("B").end, 8.5)

    def test_extend_start_back(self):
        self.c.project.clips = [vclip("X", 5, 3, 7)]
        self.c.select(["X"])
        self.c.set_playhead(4.0)
        self.assertTrue(self.c.extend_edit())
        x = self.c.project.clip("X")
        self.assertAlmostEqual(x.start, 4.0)
        self.assertAlmostEqual(x.src_in, 2.0)

    def test_blocked_by_source_end_or_nothing_selected(self):
        self.assertFalse(self.c.extend_edit())
        self.c.project.clip("B").src_len = 9.0                # ya no hay más archivo
        self.c.select(["B"])
        self.c.set_playhead(9.0)
        self.assertFalse(self.c.extend_edit())


class SplitLinkEnableTests(Base):
    def test_add_edit_all_ignores_selection(self):
        self.c.select(["B"])
        self.c.set_playhead(2.0)
        self.c.add_edit_all_tracks()
        self.assertEqual(len(self.c.project.clips_on(0)), 3)
        self.assertEqual(len(self.c.project.clips_on(3)), 2)

    def test_toggle_link(self):
        self.c.select(["A"])                                   # seleccionar A selecciona también su audio enlazado
        self.assertEqual(self.c.toggle_link(), "unlink")
        self.assertEqual(self.c.project.clip("A").link, "")
        self.assertEqual(self.c.project.clip("a").link, "")
        self.c.select(["A", "a"])
        self.assertEqual(self.c.toggle_link(), "link")
        self.assertNotEqual(self.c.project.clip("A").link, "")
        self.assertEqual(self.c.project.clip("A").link, self.c.project.clip("a").link)
        self.c.select(["B"])
        self.assertEqual(self.c.toggle_link(), "")             # uno solo no se puede enlazar
        self.c.select([])
        self.assertEqual(self.c.toggle_link(), "")

    def test_toggle_enable_hides_and_mutes_linked_pair(self):
        p = self.c.project
        self.c.select(["A"])
        self.assertFalse(self.c.toggle_enable())              # → desactivado
        self.assertFalse(p.clip("A").enabled)
        self.assertFalse(p.clip("a").enabled)                 # el audio enlazado también
        self.assertIsNone(p.top_visual_at(1.0))
        self.assertIsNone(p.audio_at(1.0, 3))
        self.assertIsNotNone(p.top_visual_at(5.0))
        self.assertTrue(self.c.toggle_enable())               # → activado otra vez
        self.assertIsNotNone(p.top_visual_at(1.0))

    def test_disabled_clips_are_not_rendered(self):
        import os
        a, b = self.c.project.clip("A"), self.c.project.clip("B")
        a.path = b.path = os.path.abspath(__file__)           # que "exista" para pasar la validación
        self.c.project.clip("a").path = a.path
        self.c.select(["A"])
        self.c.toggle_enable()
        with tempfile.TemporaryDirectory() as work:
            cmd, _ = build_render_command(self.c.project, "o.mp4", work)
        self.assertEqual(cmd.count("-i"), 1)                  # solo B (video); A y su audio quedan fuera


class MarkTests(Base):
    def test_mark_clip_and_selection(self):
        self.c.select(["B"])
        self.assertTrue(self.c.mark_clip())
        self.assertEqual((self.c.project.seq_in, self.c.project.seq_out), (4.0, 8.0))
        self.c.select(["A", "B"])
        self.c.mark_selection()
        self.assertEqual((self.c.project.seq_in, self.c.project.seq_out), (0.0, 8.0))
        self.c.select([])
        self.c.set_playhead(5.0)
        self.assertTrue(self.c.mark_clip())                   # sin selección: el clip visible bajo el cabezal
        self.assertEqual(self.c.project.seq_in, 4.0)

    def test_go_to_and_clear(self):
        self.c.set_seq_in(1.0)
        self.c.set_seq_out(3.0)
        self.c.go_to_seq_out()
        self.assertEqual(self.c.playhead, 3.0)
        self.c.go_to_seq_in()
        self.assertEqual(self.c.playhead, 1.0)
        self.c.clear_seq_in()
        self.assertIsNone(self.c.project.seq_in)
        self.assertEqual(self.c.project.seq_out, 3.0)
        self.c.clear_seq_out()
        self.assertIsNone(self.c.project.seq_out)

    def test_markers(self):
        for t in (6.0, 2.0, 4.0):
            self.c.set_playhead(t)
            self.c.add_marker(f"m{t}")
        self.assertEqual([m["t"] for m in self.c.project.markers], [2.0, 4.0, 6.0])
        self.c.set_playhead(2.0)
        self.assertTrue(self.c.go_to_next_marker())
        self.assertEqual(self.c.playhead, 4.0)
        self.assertTrue(self.c.go_to_prev_marker())
        self.assertEqual(self.c.playhead, 2.0)
        self.assertFalse(self.c.go_to_prev_marker())
        self.c.set_playhead(6.0)
        self.assertFalse(self.c.go_to_next_marker())
        self.c.set_playhead(4.2)
        self.assertTrue(self.c.delete_marker())
        self.assertEqual([m["t"] for m in self.c.project.markers], [2.0, 6.0])
        self.c.set_playhead(20.0)
        self.assertFalse(self.c.delete_marker())
        self.c.clear_markers()
        self.assertEqual(self.c.project.markers, [])

    def test_markers_survive_save_and_load_and_are_not_exported(self):
        self.c.set_playhead(3.0)
        self.c.add_marker("x")
        again = Project.from_dict(self.c.project.to_dict())
        self.assertEqual([(m["t"], m["name"]) for m in again.markers], [(3.0, "x")])
        self.assertEqual(Project.from_dict({"name": "viejo"}).markers, [])     # proyectos antiguos
        self.assertEqual(again.cropped(0, 2).markers, [])

    def test_old_project_files_load_with_enabled_clips(self):
        data = self.c.project.to_dict()
        for clip in data["clips"]:
            clip.pop("enabled")
        data.pop("markers")
        p = Project.from_dict(data)
        self.assertTrue(all(c.enabled for c in p.clips))


class PasteInsertTests(Base):
    def test_paste_insert_pushes_what_follows(self):
        self.c.select(["B"])
        self.c.copy_selection()                                # B dura 4 s
        self.c.set_playhead(4.0)
        self.c.paste_insert()
        v = spans(self.c.project, 0)
        self.assertEqual([(s[1], s[2]) for s in v], [(0.0, 4.0), (4.0, 8.0), (8.0, 12.0)])
        self.assertAlmostEqual(self.c.project.duration, 12.0)

    def test_empty_clipboard(self):
        self.assertEqual(self.c.paste_insert(), [])


if __name__ == "__main__":
    unittest.main()
