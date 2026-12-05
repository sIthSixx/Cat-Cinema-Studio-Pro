import logging
import unittest

from editor import inspector_logic as il


class TimecodeTest(unittest.TestCase):
    def test_displays(self):
        self.assertEqual(il.format_time(2.0, 25, "frames"), "50")
        self.assertEqual(il.format_time(2.0, 25, "feet35"), "3+02")        # 50 fotogramas = 3 pies y 2
        self.assertEqual(il.format_time(2.0, 25, "feet16"), "1+10")
        self.assertEqual(il.format_time(1.0, 25, "samples"), "48000")
        self.assertEqual(il.format_time(1.5, 25, "seconds"), "1.500 s")
        self.assertEqual(il.format_time(61.0, 25, "timecode"), "00:01:01:00")

    def test_rows(self):
        kw = dict(fps=25.0, playhead=2.0, duration=10.0, mark_in=1.0, mark_out=5.0, media_time=7.0)
        v = lambda mode: il.row_value(il.TimecodeRow(mode=mode, display="seconds"), **kw)       # noqa: E731
        self.assertEqual(v("current"), "2.000 s")
        self.assertEqual(v("duration"), "10.000 s")
        self.assertEqual(v("inout"), "4.000 s")
        self.assertEqual(v("remaining"), "3.000 s")                      # hasta la salida marcada
        self.assertEqual(v("media"), "7.000 s")
        kw["media_time"] = None
        self.assertEqual(v("media"), "--:--:--:--")
        kw.update(mark_in=None, mark_out=None)
        self.assertEqual(v("inout"), "10.000 s")

    def test_row_roundtrip_ignores_garbage(self):
        r = il.TimecodeRow.from_dict({"source": "xx", "mode": "duration", "display": "frames"})
        self.assertEqual((r.source, r.mode, r.display), ("active", "duration", "frames"))


class MetaNotesTest(unittest.TestCase):
    def test_clean_meta(self):
        self.assertEqual(il.clean_meta({"scene": " 12 ", "shot": "", "zzz": "x"}), {"scene": "12"})
        self.assertEqual(len(il.clamp_notes("a" * 300_000)), il.NOTES_MAX)


class LogTest(unittest.TestCase):
    def test_grouping_filter_clear(self):
        t = [100.0]
        log = il.EventLog(lambda: t[0])
        log.add("info", "hola"); log.add("error", "mal"); log.add("error", "mal"); log.add("warning", "ojo")
        self.assertEqual([e.message for e in log.shown()], ["ojo", "mal", "hola"])
        self.assertEqual(log.count("error"), 2)
        self.assertEqual([e.level for e in log.shown("warning")], ["warning", "error"])
        self.assertEqual([e.level for e in log.shown("error")], ["error"])
        log.clear(); self.assertEqual(log.shown(), [])
        self.assertEqual(il.ago(2), "ahora mismo"); self.assertEqual(il.ago(90), "hace 1 min")

    def test_handler(self):
        log = il.EventLog()
        logger = logging.getLogger("t_inspector")
        logger.setLevel(logging.DEBUG)
        h = il.LogHandler(log)
        logger.addHandler(h)
        logger.info("no se guarda"); logger.warning("sí"); logger.error("sí también")
        logger.removeHandler(h)
        self.assertEqual([e.level for e in reversed(log.shown())], ["warning", "error"])


class JobsTest(unittest.TestCase):
    def test_jobs(self):
        b = il.JobBoard()
        stopped = []
        a = b.start("Exportar", cancel=lambda: stopped.append(1))
        c = b.start("Proxies")
        b.update(a, 130); self.assertEqual(b.jobs[0].progress, 100)
        self.assertTrue(b.cancel(a)); self.assertEqual(stopped, [1])
        self.assertFalse(b.cancel(c))                 # sin función de cancelar
        b.finish(a, "cancelled"); b.finish(c, "done")
        self.assertEqual(b.running(), [])
        self.assertEqual(b.clear_finished(), 2)


if __name__ == "__main__":
    unittest.main()


class ControllerStoreTest(unittest.TestCase):
    def test_notes_and_meta_undo_and_save(self):
        import os, tempfile
        from editor.controller import Controller
        from pyedit import Project
        c = Controller()
        self.assertTrue(c.set_notes("pendiente: color"))
        self.assertFalse(c.set_notes("pendiente: color"))          # sin cambios no hay paso de deshacer
        self.assertTrue(c.set_media_meta("/x/a.mp4", {"scene": "4", "shot": " ", "zzz": "q"}))
        self.assertEqual(c.project.media_meta, {"/x/a.mp4": {"scene": "4"}})
        c.undo()
        self.assertEqual(c.project.media_meta, {})
        c.undo()
        self.assertEqual(c.project.notes, "")
        c.redo(); c.redo()
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.ccsp")
            c.project.save(p)
            q = Project.load(p)
            self.assertEqual(q.notes, "pendiente: color")
            self.assertEqual(q.media_meta["/x/a.mp4"]["scene"], "4")
        self.assertTrue(c.set_media_meta("/x/a.mp4", {}))           # vaciar los campos quita la entrada
        self.assertEqual(c.project.media_meta, {})
