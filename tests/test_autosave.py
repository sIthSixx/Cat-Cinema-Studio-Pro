"""Guardado seguro, copias automáticas con recuperación tras un cierre inesperado y volver a enlazar medios movidos."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pyedit.project import Project, TClip  # noqa: E402
from editor import autosave  # noqa: E402
from editor.controller import Controller  # noqa: E402
from editor.studio_state import find_replacements, missing_media  # noqa: E402


try:
    import PySide6.QtWidgets  # noqa: F401
    HAVE_QT = True
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan lo que usa Qt
    HAVE_QT = False


def dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


class SafeSave(unittest.TestCase):
    def test_save_replaces_the_file_and_leaves_no_temporary(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "p.ccsp")
            Project(name="uno").save(path)
            Project(name="dos").save(path)
            self.assertEqual(Project.load(path).name, "dos")
            self.assertEqual(os.listdir(d), ["p.ccsp"])

    def test_a_failed_save_keeps_the_previous_project(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "p.ccsp")
            Project(name="bueno").save(path)
            with mock.patch("json.dump", side_effect=OSError("disco lleno")):
                with self.assertRaises(OSError):
                    Project(name="malo").save(path)
            self.assertEqual(Project.load(path).name, "bueno")
            self.assertEqual(os.listdir(d), ["p.ccsp"])


class AutosaveLogic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_clean_close_leaves_nothing_to_recover(self):
        self.assertEqual(autosave.begin_session(self.data), [])
        autosave.snapshot(self.data, Project(name="Viaje"), None)
        autosave.end_session(self.data)
        self.assertEqual(autosave.begin_session(self.data), [])
        self.assertEqual(len(autosave.copies(self.data)), 1)          # la copia queda, por si acaso

    def test_a_crashed_session_offers_its_last_copy_once(self):
        autosave.begin_session(self.data)
        first = autosave.snapshot(self.data, Project(name="Viaje"), r"C:\proyectos\viaje.ccsp")
        # la sesión «se cae»: su marca queda con el número de un proceso que ya no existe
        own = os.path.join(autosave.folder(self.data), f"sesion_{os.getpid()}.json")
        info = json.loads(Path(own).read_text(encoding="utf-8"))
        info["pid"] = dead_pid()
        os.remove(own)
        with open(os.path.join(autosave.folder(self.data), f"sesion_{info['pid']}.json"), "w", encoding="utf-8") as fh:
            json.dump(info, fh)
        crashed = autosave.begin_session(self.data)
        self.assertEqual(len(crashed), 1)
        self.assertEqual(crashed[0]["copia"], first)
        self.assertEqual(crashed[0]["original"], r"C:\proyectos\viaje.ccsp")
        self.assertEqual(autosave.begin_session(self.data), [])      # solo se ofrece una vez

    def test_another_open_window_is_not_a_crash(self):
        autosave.begin_session(self.data)
        autosave.snapshot(self.data, Project(name="Abierto"), None)
        self.assertEqual(autosave.begin_session(self.data), [])      # mismo proceso vivo: no se ofrece nada

    def test_only_the_newest_copies_are_kept(self):
        autosave.begin_session(self.data)
        for i in range(autosave.KEEP + 3):
            path = autosave.snapshot(self.data, Project(name=f"p{i}"), None)
            os.utime(path, (1000 + i, 1000 + i))
            info = autosave.info_for(path)
            info["hora"] = 1000 + i
            with open(path + ".info.json", "w", encoding="utf-8") as fh:
                json.dump(info, fh)
        autosave.prune(self.data)
        left = autosave.copies(self.data)
        self.assertEqual(len(left), autosave.KEEP)
        self.assertEqual(left[0]["nombre"], f"p{autosave.KEEP + 2}")
        self.assertEqual(len(os.listdir(autosave.folder(self.data))), 2 * autosave.KEEP + 1)   # + la marca de sesión


class Relink(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "nueva" / "rodaje" / "dia1").mkdir(parents=True)
        (root / "nueva" / "otro").mkdir(parents=True)
        self.good = root / "nueva" / "rodaje" / "dia1" / "toma.mp4"
        self.decoy = root / "nueva" / "otro" / "toma.mp4"
        self.music = root / "nueva" / "Musica.WAV"
        for f in (self.good, self.decoy, self.music):
            f.write_bytes(b"x")
        self.old_take = os.path.join(self.tmp.name, "vieja", "rodaje", "dia1", "toma.mp4")
        self.old_music = os.path.join(self.tmp.name, "vieja", "musica.wav")
        self.old_gone = os.path.join(self.tmp.name, "vieja", "no_existe.mov")

    def tearDown(self):
        self.tmp.cleanup()

    def test_finds_by_name_and_prefers_the_same_folders(self):
        found = find_replacements([self.old_take, self.old_music, self.old_gone], os.path.join(self.tmp.name, "nueva"))
        self.assertEqual(found[self.old_take], str(self.good))
        self.assertEqual(found[self.old_music], str(self.music))          # sin importar mayúsculas
        self.assertNotIn(self.old_gone, found)

    def test_controller_relinks_everything_and_can_undo(self):
        c = Controller()
        p = c.project
        p.media = [self.old_take, self.old_music]
        p.media_bin = {self.old_take: "b1"}
        p.media_meta = {self.old_take: {"escena": "3"}}
        p.clips = [TClip(id="v", kind="video", path=self.old_take, track=0, start=0, src_in=0, src_out=2),
                   TClip(id="a", kind="audio", path=self.old_music, track=p.first_track("audio"), start=0,
                         src_in=0, src_out=2)]
        self.assertEqual(missing_media(p), sorted([self.old_take, self.old_music]))
        n = c.relink_media(find_replacements(missing_media(p), os.path.join(self.tmp.name, "nueva")))
        self.assertEqual(n, 2)
        self.assertEqual(missing_media(c.project), [])
        self.assertEqual(c.project.clip("v").path, str(self.good))
        self.assertEqual(c.project.media, [str(self.good), str(self.music)])
        self.assertEqual(c.project.media_bin, {str(self.good): "b1"})
        self.assertEqual(c.project.media_meta, {str(self.good): {"escena": "3"}})
        c.undo()
        self.assertEqual(c.project.clip("v").path, self.old_take)


@unittest.skipUnless(HAVE_QT, "PySide6 no está instalado")
class WindowAutosave(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data = os.path.join(self.tmp.name, "datos")

    def tearDown(self):
        self.tmp.cleanup()

    def window(self):
        from editor.main_window import MainWindow
        w = MainWindow(self.data, None)

        def close():
            w.controller.dirty = False
            w.close()
        self.addCleanup(close)
        return w

    def test_copies_only_when_something_changed(self):
        w = self.window()
        self.assertTrue(w._autosave_timer.isActive())
        self.assertEqual(w._autosave_timer.interval(), autosave.DEFAULT_MINUTES * 60_000)
        self.assertIsNone(w.autosave_now())                        # sin cambios
        w.controller.add_marker()
        first = w.autosave_now()
        self.assertTrue(first and os.path.isfile(first))
        self.assertIsNone(w.autosave_now())                        # nada nuevo desde la última copia
        w.settings.set("autosave_minutes", 0)
        w.apply_autosave_interval()
        self.assertFalse(w._autosave_timer.isActive())

    def test_recovers_the_copy_after_a_crash(self):
        from PySide6.QtWidgets import QMessageBox
        original = os.path.join(self.tmp.name, "mi_proyecto.ccsp")
        Project(name="mi_proyecto").save(original)
        autosave.begin_session(self.data)
        crashed = Project(name="mi_proyecto")
        crashed.markers = [{"t": 2.0, "name": "sin guardar", "color": "", "comment": "", "dur": 0.0}]
        autosave.snapshot(self.data, crashed, original)
        own = os.path.join(autosave.folder(self.data), f"sesion_{os.getpid()}.json")
        info = json.loads(Path(own).read_text(encoding="utf-8"))
        os.remove(own)
        info["pid"] = dead_pid()
        with open(os.path.join(autosave.folder(self.data), f"sesion_{info['pid']}.json"), "w", encoding="utf-8") as fh:
            json.dump(info, fh)
        w = self.window()
        seen = []

        def answer(box):
            seen.append(box.text())
            next(b for b in box.buttons() if b.text() == "Recuperar").click()
        with mock.patch.object(QMessageBox, "exec", answer):
            self.assertTrue(w.offer_recovery())
        self.assertIn("mi_proyecto", seen[0])
        self.assertEqual(w.controller.project.markers[0]["name"], "sin guardar")
        self.assertEqual(w.controller.path, original)              # Guardar escribe en el proyecto de verdad
        self.assertTrue(w.controller.dirty)
        self.assertFalse(w.offer_recovery())                       # una sola vez

    def test_menu_relinks_moved_media(self):
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        w = self.window()
        new_dir = os.path.join(self.tmp.name, "movidos")
        os.makedirs(new_dir)
        moved = os.path.join(new_dir, "clip.mp4")
        with open(moved, "wb") as fh:
            fh.write(b"x")
        old = os.path.join(self.tmp.name, "antes", "clip.mp4")
        w.controller.project.media = [old]
        with mock.patch.object(QFileDialog, "getExistingDirectory", return_value=new_dir), \
                mock.patch.object(QMessageBox, "information") as info:
            self.assertEqual(w.relink_missing(), 1)
        self.assertIn("1 de 1", info.call_args[0][2])
        self.assertEqual(w.controller.project.media, [os.path.abspath(moved)])
        with mock.patch.object(QMessageBox, "information") as info:
            self.assertEqual(w.relink_missing(), 0)
        self.assertIn("No falta ningún archivo", info.call_args[0][2])


if __name__ == "__main__":
    unittest.main()
