"""Tests de la lógica nueva sin Qt: estado de la app, sincronización, exportación."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import export_logic as ex  # noqa: E402
from editor import studio_state as st  # noqa: E402
from editor import sync_logic as sl  # noqa: E402
from pyedit.project import Project, TClip, new_id  # noqa: E402


def touch(folder, name):
    path = os.path.join(folder, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"x")
    return path


def clip(kind, track, start, length, **kw):
    return TClip(new_id(), kind, track, start, "x.mp4", 0.0, length, 60.0, **kw)


class FakeClock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


# --------------------------------------------------------------------------

class FilesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_data_dir_is_created_under_base(self):
        path = st.app_data_dir(self.dir)
        self.assertTrue(os.path.isdir(path))
        self.assertTrue(path.startswith(self.dir))
        self.assertTrue(path.endswith(os.path.join(st.APP_VENDOR, st.APP_NAME)))

    def test_atomic_write_roundtrip_and_no_leftovers(self):
        f = os.path.join(self.dir, "a.json")
        st.write_json_atomic(f, {"é": [1, 2]})
        self.assertEqual(st.read_json(f, None), {"é": [1, 2]})
        self.assertEqual([n for n in os.listdir(self.dir) if n.endswith(".tmp")], [])

    def test_atomic_write_failure_keeps_old_file(self):
        f = os.path.join(self.dir, "a.json")
        st.write_json_atomic(f, {"ok": 1})
        with self.assertRaises(TypeError):
            st.write_json_atomic(f, {"bad": object()})
        self.assertEqual(st.read_json(f, None), {"ok": 1})
        self.assertEqual([n for n in os.listdir(self.dir) if n.endswith(".tmp")], [])

    def test_read_json_missing_and_corrupt_return_default(self):
        self.assertEqual(st.read_json(os.path.join(self.dir, "nope.json"), 7), 7)
        bad = os.path.join(self.dir, "bad.json")
        with open(bad, "w") as fh:
            fh.write("{no es json")
        with self.assertLogs(level="ERROR"):               # un JSON dañado se avisa en el log
            self.assertEqual(st.read_json(bad, "d"), "d")

    def test_fmt_time(self):
        self.assertEqual(st.fmt_time_ms(0), "00:00")
        self.assertEqual(st.fmt_time_ms(65_400), "01:05")
        self.assertEqual(st.fmt_time_ms(3_725_000), "1:02:05")
        self.assertEqual(st.fmt_time_ms(-5), "00:00")


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "settings.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_when_file_missing(self):
        s = st.Settings(self.path)
        self.assertEqual(s.get("theme"), st.THEMES[0])
        self.assertAlmostEqual(s.volume(), 0.8)
        self.assertFalse(s.get("source_auto_play"))          # Origen no suena solo al abrir un archivo

    def test_save_and_reload(self):
        s = st.Settings(self.path)
        s.set("default_volume", 0.3)
        s.update({"theme": st.THEMES[1], "last_tab": 2})
        self.assertTrue(s.save())
        again = st.Settings(self.path)
        self.assertAlmostEqual(again.volume(), 0.3)
        self.assertEqual(again.get("theme"), st.THEMES[1])
        self.assertEqual(again.get("last_tab"), 2)

    def test_unknown_theme_and_bad_volume_fall_back(self):
        st.write_json_atomic(self.path, {"theme": "Rosa", "default_volume": "mucho"})
        s = st.Settings(self.path)
        self.assertEqual(s.get("theme"), st.THEMES[0])
        self.assertAlmostEqual(s.volume(), 0.8)

    def test_volume_is_clamped(self):
        s = st.Settings(self.path)
        s.set("default_volume", 7)
        self.assertEqual(s.volume(), 1.0)
        s.set("default_volume", -2)
        self.assertEqual(s.volume(), 0.0)

    def test_non_dict_file_is_ignored(self):
        st.write_json_atomic(self.path, [1, 2, 3])
        self.assertEqual(st.Settings(self.path).get("theme"), st.THEMES[0])

    def test_capture_dir_default_and_custom(self):
        s = st.Settings(self.path)
        self.assertTrue(s.capture_dir().endswith(os.path.join("Pictures", "CatCinemaStudioPro")))
        s.set("capture_folder", "/tmp/caps")
        self.assertEqual(s.capture_dir(), "/tmp/caps")


class UserListsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.data = os.path.join(self.dir, "data")
        os.makedirs(self.data)
        self.files = [touch(self.dir, f"m{i}.mp4") for i in range(15)]

    def tearDown(self):
        self.tmp.cleanup()

    def test_recents_most_recent_first_without_duplicates_and_capped(self):
        u = st.UserLists(self.data)
        for f in self.files:
            u.add_recent(f)
        u.add_recent(self.files[3])
        self.assertEqual(len(u.recents), st.RECENTS_MAX)
        self.assertEqual(u.recents[0], os.path.abspath(self.files[3]))
        self.assertEqual(len(set(u.recents)), len(u.recents))

    def test_resume_position_rules(self):
        u = st.UserLists(self.data)
        f = self.files[0]
        self.assertEqual(u.resume_position(f, 60_000), 0)             # nunca visto
        u.remember_position(f, 500)
        self.assertEqual(u.resume_position(f, 60_000), 0)             # casi al inicio
        u.remember_position(f, 30_000)
        self.assertEqual(u.resume_position(f, 60_000), 30_000)
        u.remember_position(f, 59_500)
        self.assertEqual(u.resume_position(f, 60_000), 0)             # terminó: vuelve a empezar

    def test_save_load_roundtrip_and_missing_files_are_dropped(self):
        u = st.UserLists(self.data)
        u.add_recent(self.files[2])
        u.add_recent_project(self.files[3])
        u.remember_position(self.files[5], 9999)
        self.assertTrue(u.save())
        again = st.UserLists(self.data)
        self.assertEqual(again.recents, [os.path.abspath(self.files[2])])
        self.assertEqual(again.recent_projects, [os.path.abspath(self.files[3])])
        self.assertEqual(again.history[os.path.abspath(self.files[5])], 9999)

    def test_corrupt_files_do_not_crash(self):
        for name in st.UserLists.FILES.values():
            with open(os.path.join(self.data, name), "w") as fh:
                fh.write("###")
        with self.assertLogs(level="ERROR"):
            u = st.UserLists(self.data)
        self.assertEqual((u.recents, u.history), ([], {}))

    def test_wrongly_shaped_json_is_ignored(self):
        st.write_json_atomic(os.path.join(self.data, "recents.json"), {"a": 1})
        st.write_json_atomic(os.path.join(self.data, "history.json"), [1, 2])
        u = st.UserLists(self.data)
        self.assertEqual((u.recents, u.history), ([], {}))


class BrowserTests(unittest.TestCase):
    def test_list_dir_one_level_only_media_and_folders(self):
        with tempfile.TemporaryDirectory() as d:
            a = touch(d, "b.mp4")
            touch(d, "sub/a.MP3")
            touch(d, ".oculta/x.mp4")
            touch(d, "notas.txt")
            dirs, files = st.list_dir(d)
            self.assertEqual([os.path.basename(x) for x in dirs], ["sub"])
            self.assertEqual(files, [a])
            self.assertEqual(st.list_dir(os.path.join(d, "no-existe")), ([], []))

    def test_browser_roots_have_names_and_exist(self):
        roots = st.browser_roots()
        self.assertTrue(roots)
        for name, path in roots:
            self.assertTrue(name)
            self.assertTrue(os.path.isdir(path))


class PlayModeTests(unittest.TestCase):
    def test_cycle(self):
        self.assertEqual(st.cycle_mode("Normal"), "Repetir")
        self.assertEqual(st.cycle_mode("Repetir"), "Aleatorio")
        self.assertEqual(st.cycle_mode("Aleatorio"), "Normal")
        self.assertEqual(st.cycle_mode("???"), "Normal")

    def test_next_normal_wraps(self):
        self.assertEqual(st.next_index(0, 3, "Normal"), 1)
        self.assertEqual(st.next_index(2, 3, "Normal"), 0)
        self.assertEqual(st.next_index(-1, 3, "Normal"), 0)

    def test_next_repeat_stays(self):
        self.assertEqual(st.next_index(1, 3, "Repetir"), 1)
        self.assertEqual(st.next_index(-1, 3, "Repetir"), 0)

    def test_next_random_never_repeats_current_when_possible(self):
        for current in range(4):
            for first in range(4):
                for second in range(3):
                    seq = iter([first, second])
                    idx = st.next_index(current, 4, "Aleatorio", rand=lambda n: next(seq) % n)
                    self.assertNotEqual(idx, current)
                    self.assertTrue(0 <= idx < 4)

    def test_next_random_single_item(self):
        self.assertEqual(st.next_index(0, 1, "Aleatorio", rand=lambda n: 0), 0)

    def test_empty_list(self):
        self.assertEqual(st.next_index(0, 0, "Normal"), -1)
        self.assertEqual(st.previous_index(0, 0), -1)

    def test_previous_wraps(self):
        self.assertEqual(st.previous_index(2, 3), 1)
        self.assertEqual(st.previous_index(0, 3), 2)
        self.assertEqual(st.previous_index(-1, 3), 2)


class EditPointTests(unittest.TestCase):
    def setUp(self):
        self.p = Project()
        self.p.clips = [clip("video", 0, 2, 3), clip("audio", 3, 2, 3), clip("video", 0, 8, 2)]

    def test_points_sorted_unique_with_zero(self):
        self.assertEqual(st.edit_points(self.p), [0.0, 2.0, 5.0, 8.0, 10.0])

    def test_previous_and_next(self):
        pts = st.edit_points(self.p)
        self.assertEqual(st.next_edit(pts, 0.0), 2.0)
        self.assertEqual(st.next_edit(pts, 2.0), 5.0)          # no se queda en el mismo punto
        self.assertIsNone(st.next_edit(pts, 10.0))
        self.assertEqual(st.previous_edit(pts, 5.0), 2.0)
        self.assertEqual(st.previous_edit(pts, 5.2), 5.0)
        self.assertEqual(st.previous_edit(pts, 0.0), 0.0)

    def test_empty_project(self):
        pts = st.edit_points(Project())
        self.assertEqual(pts, [0.0])
        self.assertIsNone(st.next_edit(pts, 0.0))


class SourceMarksTests(unittest.TestCase):
    def test_default_span_is_whole_file(self):
        self.assertEqual(st.SourceMarks().span_seconds(), (0.0, None))

    def test_in_and_out_span(self):
        m = st.SourceMarks()
        m.set_in(2500, 10_000)
        m.set_out(7000, 10_000)
        self.assertEqual(m.span_seconds(), (2.5, 7.0))

    def test_out_before_in_clears_the_other_mark(self):
        m = st.SourceMarks()
        m.set_in(5000, 10_000)
        m.set_out(3000, 10_000)
        self.assertIsNone(m.in_ms)
        self.assertEqual(m.out_ms, 3000)
        m.set_in(4000, 10_000)
        self.assertIsNone(m.out_ms)

    def test_marks_are_clamped_to_duration(self):
        m = st.SourceMarks()
        m.set_out(99_999, 10_000)
        m.set_in(-50, 10_000)
        self.assertEqual((m.in_ms, m.out_ms), (0, 10_000))

    def test_in_at_zero_is_a_real_mark(self):
        m = st.SourceMarks()
        m.set_in(0, 10_000)
        self.assertEqual(m.span_seconds(), (0.0, None))

    def test_clear(self):
        m = st.SourceMarks()
        m.set_in(1, 10)
        m.clear()
        self.assertEqual((m.in_ms, m.out_ms), (None, None))


class MissingMediaTests(unittest.TestCase):
    def test_reports_only_missing_files_once_each(self):
        with tempfile.TemporaryDirectory() as d:
            here = touch(d, "ok.mp4")
            gone = os.path.join(d, "gone.mp4")
            p = Project()
            p.clips = [clip("video", 0, 0, 2), clip("audio", 3, 0, 2), clip("text", 1, 0, 2)]
            p.clips[0].path = here
            p.clips[1].path = gone
            p.clips[2].path = ""                       # los textos no tienen archivo
            p.clips.append(clip("video", 0, 5, 2))
            p.clips[3].path = gone                     # repetido: se informa una sola vez
            self.assertEqual(st.missing_media(p), [gone])
            self.assertEqual(st.missing_media(Project()), [])


class TargetTrackTests(unittest.TestCase):
    def test_tracks(self):
        p = Project()
        self.assertEqual(p.tracks[st.target_track(p, "a.mp4", True)].kind, "video")
        self.assertEqual(p.tracks[st.target_track(p, "a.png", False)].kind, "video")
        self.assertEqual(p.tracks[st.target_track(p, "a.mp3", False)].kind, "audio")


# --------------------------------------------------------------------------

class PlayClockTests(unittest.TestCase):
    def test_runs_stops_and_seeks(self):
        mono = FakeClock()
        c = sl.PlayClock(mono)
        self.assertEqual(c.now(), 0.0)
        c.start(2.0)
        mono.t += 1.5
        self.assertAlmostEqual(c.now(), 3.5)
        c.seek(10.0)
        mono.t += 0.5
        self.assertAlmostEqual(c.now(), 10.5)
        self.assertAlmostEqual(c.stop(), 10.5)
        mono.t += 99
        self.assertAlmostEqual(c.now(), 10.5)               # detenido: no avanza
        self.assertFalse(c.running)

    def test_rate(self):
        mono = FakeClock()
        c = sl.PlayClock(mono)
        c.rate = 2.0
        c.start(0.0)
        mono.t += 1.0
        self.assertAlmostEqual(c.now(), 2.0)

    def test_seek_while_stopped_keeps_it_stopped(self):
        mono = FakeClock()
        c = sl.PlayClock(mono)
        c.seek(4.0)
        mono.t += 3
        self.assertEqual(c.now(), 4.0)

    def test_negative_start_clamped(self):
        c = sl.PlayClock(FakeClock())
        c.start(-3)
        self.assertEqual(c.now(), 0.0)


class WindowAndSeekTests(unittest.TestCase):
    def test_playback_window(self):
        self.assertIsNone(sl.playback_window(0.0, 0.0))
        self.assertEqual(sl.playback_window(10.0, 3.0), (3.0, 10.0))
        self.assertEqual(sl.playback_window(10.0, 10.0), (0.0, 10.0))      # al final: reinicia
        self.assertEqual(sl.playback_window(10.0, 9.97), (0.0, 10.0))
        self.assertEqual(sl.playback_window(10.0, 50.0), (0.0, 10.0))      # cabezal fuera de la secuencia

    def test_needs_seek_tolerances(self):
        self.assertFalse(sl.needs_seek(1000, 1200, playing=True))
        self.assertTrue(sl.needs_seek(1000, 1300, playing=True))
        self.assertFalse(sl.needs_seek(1000, 1015, playing=False))
        self.assertTrue(sl.needs_seek(1000, 1050, playing=False))

    def test_to_ms(self):
        self.assertEqual(sl.to_ms(1.2), 1200)
        self.assertEqual(sl.to_ms(2.0004), 2000)
        self.assertEqual(sl.to_ms(0), 0)
        self.assertEqual(sl.to_ms(-1), 0)


class OverlayTests(unittest.TestCase):
    W, H, w, h = 1000.0, 500.0, 200.0, 50.0

    def test_positions_match_render_rules(self):
        o = lambda pos: sl.overlay_origin(pos, self.W, self.H, self.w, self.h)  # noqa: E731
        self.assertEqual(o("center"), (400.0, 225.0))
        self.assertEqual(o("top"), (400.0, 40.0))
        self.assertEqual(o("bottom"), (400.0, 410.0))
        self.assertEqual(o("top-left"), (50.0, 40.0))
        self.assertEqual(o("top-right"), (750.0, 40.0))
        self.assertEqual(o("bottom-left"), (50.0, 410.0))
        self.assertEqual(o("bottom-right"), (750.0, 410.0))

    def test_unknown_position_is_centered(self):
        self.assertEqual(sl.overlay_origin("???", self.W, self.H, self.w, self.h), (400.0, 225.0))

    def test_every_render_position_has_an_overlay_position(self):
        from pyedit.core import _POS
        for name in _POS:
            self.assertNotEqual(sl.overlay_origin(name, 1000, 500, 100, 50), None)
        # y de "bottom" debe quedar dentro del cuadro
        _, y = sl.overlay_origin("bottom", 1000, 500, 100, 50)
        self.assertLess(y + 50, 500)

    def test_font_scaling(self):
        self.assertEqual(sl.scaled_font_px(64, 1080, 540), 32)
        self.assertEqual(sl.scaled_font_px(8, 1080, 100), 6)       # nunca ilegible
        self.assertEqual(sl.scaled_font_px(40, 0, 100), 40)

    def test_color_names(self):
        self.assertEqual(sl.qt_color_name("white"), "white")
        self.assertEqual(sl.qt_color_name("white@0.5"), "white")
        self.assertEqual(sl.qt_color_name("0xFF8800"), "#FF8800")
        self.assertEqual(sl.qt_color_name("#11223344"), "#44112233")
        self.assertEqual(sl.qt_color_name(""), "white")
        self.assertEqual(sl.qt_color_name("@0.5"), "white")

    def test_fit_rect_letterbox(self):
        self.assertEqual(sl.fit_rect(1920, 1080, 800, 800), (0.0, (800 - 450) / 2, 800.0, 450.0))
        x, y, w, h = sl.fit_rect(1080, 1920, 800, 400)
        self.assertAlmostEqual(h, 400.0)
        self.assertAlmostEqual(w, 225.0)
        self.assertAlmostEqual(x, (800 - 225) / 2)
        self.assertEqual(sl.fit_rect(0, 0, 100, 50), (0.0, 0.0, 100.0, 50.0))


class InspectorFieldTests(unittest.TestCase):
    def test_fields_per_kind(self):
        self.assertIn("speed", sl.inspector_fields("video"))
        self.assertNotIn("volume", sl.inspector_fields("video"))
        self.assertIn("volume", sl.inspector_fields("audio"))
        self.assertIn("duration", sl.inspector_fields("image"))
        self.assertNotIn("speed", sl.inspector_fields("image"))
        self.assertIn("text", sl.inspector_fields("text"))
        self.assertEqual(sl.inspector_fields("???"), ["name"])

    def test_every_field_is_editable_by_the_engine(self):
        """El Inspector solo debe ofrecer propiedades que Project.set_props acepta."""
        p = Project()
        for kind in ("video", "audio", "image", "text"):
            c = clip(kind, 0 if kind != "audio" else 3, 0, 5)
            p.clips = [c]
            for field in sl.inspector_fields(kind):
                value = {"name": "n", "text": "t", "color": "red", "position": "top", "box": True}.get(field, 1.0)
                if field == "size":
                    value = 40
                p.set_props(c.id, **{field: value})        # no debe lanzar KeyError


class ExportLogicTests(unittest.TestCase):
    def test_presets(self):
        for name in ex.PRESETS:
            opts = ex.preset_options(name)
            self.assertIn("crf", opts)
        self.assertEqual(ex.preset_options("no existe"), ex.preset_options(ex.DEFAULT_PRESET))
        ex.preset_options(ex.DEFAULT_PRESET)["crf"] = 0           # devuelve copia
        self.assertNotEqual(ex.PRESETS[ex.DEFAULT_PRESET]["crf"], 0)

    def test_preset_options_are_valid_render_arguments(self):
        import inspect
        from pyedit.project import build_render_command
        accepted = set(inspect.signature(build_render_command).parameters)
        for name in ex.PRESETS:
            self.assertTrue(set(ex.preset_options(name)) <= accepted, name)

    def test_output_size_even(self):
        p = Project(width=1921, height=1081)
        self.assertEqual(ex.output_size(p), (1920, 1080))
        self.assertEqual(ex.output_size(Project(width=1920, height=1080), 0.5), (960, 540))
        self.assertEqual(ex.output_size(Project(width=3, height=3), 0.1), (2, 2))

    def test_unique_path(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "v.mp4")
            self.assertEqual(ex.unique_path(f), f)
            touch(d, "v.mp4")
            self.assertEqual(ex.unique_path(f), os.path.join(d, "v (2).mp4"))
            touch(d, "v (2).mp4")
            self.assertEqual(ex.unique_path(f), os.path.join(d, "v (3).mp4"))

    def test_safe_filename_and_suggestion(self):
        self.assertEqual(ex.safe_filename('a<b>:c/d\\e?"'), "a_b__c_d_e__")
        self.assertEqual(ex.safe_filename("  ..  "), "secuencia")
        self.assertEqual(ex.safe_filename(""), "secuencia")
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ex.suggest_output("Mi video", d), os.path.join(d, "Mi video.mp4"))
            touch(d, "Mi video.mp4")
            self.assertEqual(ex.suggest_output("Mi video", d), os.path.join(d, "Mi video (2).mp4"))


if __name__ == "__main__":
    unittest.main()
