"""Fluidez del editor: el cabezal no redibuja toda la línea de tiempo, Controles de efectos no toca nada que no cambió y
el reloj de reproducción entrega cada fotograma de la secuencia (24, 60, 120 fps…) sin saltarse ninguno."""
import unittest

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError:                         # las pruebas sin Qt (las de GitHub) se saltan este archivo
    raise unittest.SkipTest("PySide6 no está instalado")

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from editor.controller import Controller  # noqa: E402
from pyedit.media import MediaCache  # noqa: E402

app = QApplication.instance() or QApplication([])


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.clip = os.path.join(cls.tmp.name, "c.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30",
                        "-f", "lavfi", "-i", "sine", "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", cls.clip], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def controller(self):
        c = Controller()
        c.insert_media(self.clip, 0, 0.0)
        return c


class TimelinePaintCache(Base):
    def test_moving_the_playhead_reuses_the_painted_timeline(self):
        from editor.timeline_widget import HEADER_W, TimelineCanvas
        c = self.controller()
        canvas = TimelineCanvas(c, MediaCache(os.path.join(self.tmp.name, "cache")), "dark")
        canvas.resize(900, 300)
        canvas.show()
        app.processEvents()
        first = canvas.grab()                                   # pinta y guarda el fondo
        self.assertTrue(canvas._static_ok)
        static = canvas._static
        with mock.patch.object(canvas, "_paint_static", wraps=canvas._paint_static) as paint:
            for t in (0.5, 1.0, 1.5, 2.0):
                c.set_playhead(t)
                app.processEvents()
                canvas.repaint()
            self.assertEqual(paint.call_count, 0)              # el cabezal solo repinta su franja
        self.assertIs(canvas._static, static)
        after = canvas.grab().toImage()
        x = int(canvas.view.x_of(2.0))
        self.assertGreater(x, HEADER_W)
        color = after.pixelColor(x, after.height() - 4)
        self.assertEqual(color.name(), canvas.pal["playhead"].name())   # la línea roja está donde debe
        self.assertNotEqual(first.toImage(), after)
        c.set_playhead(0.0)
        c.notify("project")
        self.assertFalse(canvas._static_ok)                     # un cambio de verdad vuelve a pintar el fondo
        canvas.close()


class EffectControlsCache(Base):
    def test_unchanged_rows_are_not_touched_while_playing(self):
        from editor.effect_controls import EffectControls, RowWidget
        c = self.controller()
        panel = EffectControls(c)
        panel.resize(420, 600)
        panel.show()
        video = [cl for cl in c.project.clips if cl.kind == "video"][0]
        c.select([video.id])
        panel.refresh(force=True)
        app.processEvents()
        self.assertTrue(panel._rows)
        calls = []
        real = RowWidget.show_state

        def spy(rw, st, *a):
            calls.append(rw._shown is not None and rw._shown[0] == st)
            return real(rw, st, *a)

        with mock.patch.object(RowWidget, "show_state", spy):
            with mock.patch("editor.effect_controls.ScrubField.setValue") as set_value:
                for t in (0.2, 0.4, 0.6):
                    c.set_playhead(t)
                    panel.refresh()
                self.assertEqual(set_value.call_count, 0)        # sin keyframes nada cambió: ningún campo se toca
        self.assertTrue(calls and all(calls))
        rw = panel._rows[0]
        rw._drag_start()
        self.assertIsNone(rw._shown)                            # al arrastrar se vuelve a enseñar todo
        rw._drag_end()
        panel.close()


class PropertiesLiveDrag(Base):
    def test_dragging_a_number_changes_the_clip_live_with_one_undo(self):
        from editor import controls_logic as cl
        from editor.inspector import InspectorPanel
        c = self.controller()
        panel = InspectorPanel(c)
        video = [x for x in c.project.clips if x.kind == "video"][0]
        c.select([video.id])
        panel.refresh()
        rw = next(r for r in panel._rows if r.row.key == "scale")
        sp = rw.spins["scale"]
        undo = len(c._undo)
        drags = []
        c.subscribe(lambda ev: drags.append(ev) if ev == "drag" else None)
        sp.pressed.emit()
        for v in (110.0, 130.0, 150.0):
            sp.live.emit(v)
            st = cl.row_state(rw.row, c.project.clip(video.id), c.local_time(c.project.clip(video.id)))
            self.assertAlmostEqual(cl.to_display("scale", st.values["scale"], c.project.width, c.project.height), v,
                                   places=1)                    # el clip ya cambió: el visor lo enseña en vivo
        sp.valueChanged.emit(150.0)                             # al soltar llega el valor final: no es otro paso
        sp.released.emit()
        self.assertEqual(len(drags), 3)
        self.assertEqual(len(c._undo), undo + 1)                # todo el arrastre es un solo paso de deshacer
        self.assertIsNone(panel._drag_token)
        c.undo()
        st = cl.row_state(rw.row, c.project.clip(video.id), 0.0)
        self.assertAlmostEqual(cl.to_display("scale", st.values["scale"], c.project.width, c.project.height), 100.0,
                               places=1)
        panel.close()


class SourceScrub(Base):
    def test_dragging_on_the_source_strip_shows_frames_and_hands_back(self):
        from editor.main_window import MainWindow
        import time
        w = MainWindow(os.path.join(self.tmp.name, "data"), None)
        self.addCleanup(lambda: (setattr(w.controller, "dirty", False), w.close()))
        w.resize(1400, 850)
        w.show()
        src = w.source
        src.audio.setVolume(0.0)
        src.load(self.clip)
        app.processEvents()
        src._scrub_begin()
        self.assertTrue(src._sfs.fast_scrub)
        painted = []
        real = src.stage.pane.set_image
        src.stage.pane.set_image = lambda img: (painted.append(img.cacheKey()), real(img))[1]
        end = time.time() + 15
        for t in (0.5, 1.0, 1.5, 2.0, 2.5):
            src._strip_seek(t)
            while time.time() < end and src._sfs.get(int(round(t * src._sproj.fps))) is None:
                app.processEvents()
                time.sleep(0.01)
            app.processEvents()
        self.assertGreaterEqual(len(set(painted)), 4)            # se ve cada sitio por el que pasas
        self.assertFalse(src.stage.pane.isHidden())             # (la pestaña puede no estar delante)
        src._strip_released()
        self.assertFalse(src._sfs.fast_scrub)
        self.assertAlmostEqual(src.player.position() / 1000.0, 2.5, delta=0.2)   # el reproductor retoma ahí
        end = time.time() + 1
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        if src.stage.pane.isHidden():                           # el reproductor (en pausa) ya trajo el cuadro de ahí:
            frame = src.stage.video.videoSink().videoFrame()     # solo entonces se le devuelve, nunca a negro
            self.assertTrue(frame.isValid())
            self.assertAlmostEqual(frame.startTime() / 1e6, 2.5, delta=0.1)
            self.assertIsNone(src._hold_ms)
            return
        self.assertFalse(src.stage.pane.isHidden())             # en pausa no se va a negro: sigue el último fotograma

        class Frame:                                            # el reproductor trae su cuadro de ese instante
            def startTime(self):
                return src.player.position() * 1000
        src._on_player_frame(Frame())
        end = time.time() + 1
        while time.time() < end and not src.stage.pane.isHidden():
            app.processEvents()
            time.sleep(0.01)
        self.assertTrue(src.stage.pane.isHidden())              # y entonces el reproductor vuelve a enseñar el video
        self.assertIsNone(src._hold_ms)

    def test_a_click_without_dragging_never_leaves_the_monitor_black(self):
        """Clic sin arrastrar: si el reproductor (en pausa) no trae el cuadro, se queda la imagen exacta con el video
        nativo oculto (encima la taparía de negro); se le vuelve a pedir unas veces y, cuando llega, vuelve el video."""
        from editor.main_window import MainWindow
        import time
        w = MainWindow(os.path.join(self.tmp.name, "data"), None)
        self.addCleanup(lambda: (setattr(w.controller, "dirty", False), w.close()))
        w.resize(1400, 850)
        w.show()
        src = w.source
        src.audio.setVolume(0.0)
        src.load(self.clip)
        end = time.time() + 8
        while time.time() < end and src.player.duration() <= 0:
            app.processEvents()
            time.sleep(0.01)
        asked = []
        src.player.setPosition = lambda ms: asked.append(ms)    # el reproductor no responde al salto
        src._scrub_begin()
        src._strip_seek(2.0)
        n = int(round(2.0 * src._sproj.fps))
        end = time.time() + 15
        while time.time() < end and src._sfs.get(n) is None:
            app.processEvents()
            time.sleep(0.01)
        app.processEvents()
        src._strip_released()
        self.assertIn(2000, asked)
        self.assertFalse(src.stage.pane.isHidden())             # la imagen exacta de donde hiciste clic…
        self.assertTrue(src.stage.video.isHidden())             # …sin el video nativo encima (sería negro)
        for _ in range(5):                                      # la red de seguridad no devuelve a un video sin cuadro
            src._scrub_safety()
        self.assertLessEqual(asked.count(2000), 4)              # se le pide otra vez, pero no sin fin
        self.assertGreaterEqual(asked.count(2000), 2)
        self.assertFalse(src.stage.pane.isHidden())
        self.assertTrue(src.stage.video.isHidden())
        self.assertEqual(src._hold_ms, 2000)

        class Frame:                                            # por fin llega el cuadro de ese instante
            def startTime(self):
                return src.player.position() * 1000
        src._on_player_frame(Frame())
        end = time.time() + 1
        while time.time() < end and not src.stage.pane.isHidden():
            app.processEvents()
            time.sleep(0.01)
        self.assertTrue(src.stage.pane.isHidden())              # y entonces vuelve el video, ya con su cuadro
        self.assertFalse(src.stage.video.isHidden())
        self.assertIsNone(src._hold_ms)


class EyedropperCursor(Base):
    def test_the_mouse_becomes_a_dropper_that_stays_on_top(self):
        from editor.eyedropper_overlay import TIP, EyedropperOverlay
        from editor.monitors import Stage
        stage = Stage(True)
        stage.resize(640, 360)
        stage.show()
        eye = EyedropperOverlay(stage)
        cur = eye.cursor()
        self.assertFalse(cur.pixmap().isNull())                 # no es la cruz: es un gotero dibujado
        self.assertEqual((cur.hotSpot().x(), cur.hotSpot().y()), TIP)   # el color se toma en la punta
        eye.start(stage.rect())
        stage.show_frame(bytes(64 * 36 * 3), 64, 36)            # llegan fotogramas mientras el gotero está activo
        app.processEvents()
        self.assertIs(stage.childAt(stage.rect().center()), eye)
        stage.close()


class ToolCursors(Base):
    def test_the_razor_is_a_blade_in_the_panel_and_on_the_timeline(self):
        from editor import timeline_widget as tw
        from editor.icon_data import ICONS
        self.assertNotIn("circle", ICONS["razor"])              # ya no son unas tijeras
        cur = tw._cursor_for("razor")
        self.assertFalse(cur.pixmap().isNull())                 # el cursor de la línea de tiempo es la cuchilla
        self.assertLess(cur.hotSpot().x(), 8)                   # y corta en su punta (arriba a la izquierda)
        self.assertLess(cur.hotSpot().y(), 8)
        for kind in ("zoom", "ripple", "roll", "stretch", "slip", "slide", "forward"):
            self.assertFalse(tw._cursor_for(kind).pixmap().isNull(), kind)   # cada herramienta, su cursor
        self.assertEqual(tw._cursor_for("resize"), tw.Qt.CursorShape.SizeHorCursor)


class PlaybackClock(Base):
    def run_engine(self, fps, rate_hz, ticks_ms, speed=1.0):
        """Simula el reloj con un temporizador que llega con vaivén; devuelve los fotogramas que se enseñaron."""
        from editor import monitors
        c = self.controller()
        c.project.fps = fps
        engine = monitors.PlaybackEngine(c)
        engine.playing, engine.rate, engine.rate_hz = True, speed, rate_hz
        shown = []
        c.subscribe(lambda ev: shown.append(int(round(c.playhead * fps))) if ev == "playhead" else None)
        now = [0.0]
        engine.clock.now = lambda: now[0] * speed
        clock = [100.0]
        with mock.patch.object(monitors.time, "monotonic", lambda: clock[0]):
            for dt in ticks_ms:
                now[0] += dt / 1000.0
                clock[0] += dt / 1000.0
                engine._tick()
        engine.timer.stop()
        return shown

    def jitter(self, base_ms, n):
        return [base_ms + (3.0 if i % 3 == 0 else -1.5) for i in range(n)]

    def test_every_frame_is_shown_at_the_sequence_rate(self):
        for fps in (24.0, 25.0, 30.0, 60.0):
            ticks = self.jitter(500.0 / fps, int(fps * 2 * 3))        # 3 s con medio fotograma por tic
            shown = self.run_engine(fps, min(fps, 60.0), ticks)
            self.assertEqual(shown, sorted(set(shown)), fps)          # nunca repite ni vuelve atrás
            gaps = [b - a for a, b in zip(shown, shown[1:])]
            self.assertEqual(max(gaps), 1, f"{fps} fps: se saltó una imagen")
            self.assertGreaterEqual(len(shown), int(fps * 2.9))

    def test_more_frames_than_the_screen_are_capped(self):
        ticks = self.jitter(4.0, 750)                                  # 3 s de una secuencia de 120 fps
        shown = self.run_engine(120.0, 60.0, ticks)
        self.assertLessEqual(len(shown), 60 * 3 + 5)                   # la pantalla de 60 Hz no enseña más
        self.assertGreaterEqual(len(shown), 60 * 3 * 0.85)


class SourceOpenAndFullscreen(Base):
    """Doble clic en un video del panel Proyecto: el Origen enseña su cuadro (parado no pinta nada) y salta a donde se
    pidió. Pantalla completa: el video nativo se rehace al cambiar de ventana; mientras, se ve el cuadro como imagen."""

    def window(self):
        from editor.main_window import MainWindow
        w = MainWindow(os.path.join(self.tmp.name, "data"), None)
        self.addCleanup(lambda: (setattr(w.controller, "dirty", False), w.close()))
        w.resize(1400, 850)
        w.show()
        w.source.audio.setVolume(0.0)
        return w

    def wait(self, cond, seconds=8.0):
        import time
        end = time.time() + seconds
        while time.time() < end and not cond():
            app.processEvents()
            time.sleep(0.01)
        return cond()

    def test_opening_a_video_leaves_it_paused_on_its_frame_and_at_the_asked_time(self):
        from PySide6.QtMultimedia import QMediaPlayer
        w = self.window()
        src = w.source
        w.project_panel.open_in_source.emit(self.clip, None)
        self.assertTrue(self.wait(lambda: src.player.playbackState() == QMediaPlayer.PlaybackState.PausedState))
        w.project_panel.open_in_source.emit(self.clip, 2500)
        self.assertTrue(self.wait(lambda: abs(src.player.position() - 2500) < 200))
        self.assertEqual(src.player.playbackState(), QMediaPlayer.PlaybackState.PausedState)   # no arranca solo

    def test_if_the_first_frame_never_comes_it_is_asked_again(self):
        """Recién abierto y en pausa, a veces el reproductor no trae su primer cuadro (el visor se quedaría en negro): se
        le vuelve a pedir, luego se carga el archivo otra vez (una sola) y se le pide de nuevo; en cuanto llegó uno, ya
        no."""
        from PySide6.QtMultimedia import QMediaPlayer
        w = self.window()
        src = w.source
        w.project_panel.open_in_source.emit(self.clip, None)
        self.assertTrue(self.wait(lambda: src.player.playbackState() == QMediaPlayer.PlaybackState.PausedState))
        asked = []
        src.player.setPosition = lambda ms: asked.append("cuadro")          # el reproductor no responde
        src.player.stop = lambda: None
        src.player.setSource = lambda url: asked.append("recarga") if url.toLocalFile() else None
        src._open_frames, src._open_tries = 0, 0                # como si no hubiera llegado ningún cuadro
        for _ in range(5):
            src._open_check(src.path)
        self.assertEqual(asked, ["cuadro", "recarga", "cuadro"])          # cada vez más a fondo, pero no sin fin
        self.assertEqual(src._pending[0], "seek")               # al recargar vuelve al mismo instante
        asked.clear()
        src._open_frames, src._open_tries = 1, 0                # ya llegó uno: nada que hacer
        src._open_check(src.path)
        self.assertEqual(asked, [])
        src._open_frames = 0
        src._open_check("otro.mp4")                             # un aviso de un archivo anterior no hace nada
        self.assertEqual(asked, [])

    def test_fullscreen_keeps_the_picture_until_the_player_draws_again(self):
        from PySide6.QtGui import QImage
        w = self.window()
        src = w.source
        src.load(self.clip)
        self.wait(lambda: src.player.duration() > 0)
        img = QImage(320, 180, QImage.Format.Format_RGB32)
        img.fill(0xFF3366AA)

        class Frame:
            def toImage(self):
                return img

            def startTime(self):
                return src.player.position() * 1000

        class Sink:
            def videoFrame(self):
                return Frame()
        src.stage.video.videoSink = lambda: Sink()                # el cuadro que tiene el reproductor
        src.toggle_fullscreen()
        app.processEvents()
        self.assertTrue(src._fs)
        self.assertFalse(src.stage.pane.isHidden())             # la imagen, no el video nativo recién rehecho
        self.assertEqual(src.stage.pane.geometry(), src.stage.frame_rect())
        src.exit_fullscreen()
        app.processEvents()
        self.assertFalse(src._fs)
        self.assertFalse(src.stage.pane.isHidden())             # de vuelta, igual hasta que llegue un cuadro
        src._on_player_frame(Frame())
        self.assertTrue(self.wait(lambda: src.stage.pane.isHidden(), 2.0))   # y entonces vuelve el video


if __name__ == "__main__":
    unittest.main()
