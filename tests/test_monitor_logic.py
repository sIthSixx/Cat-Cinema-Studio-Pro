import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import monitor_logic as ml  # noqa: E402


class TypedTimeTest(unittest.TestCase):
    def test_forms(self):
        p = ml.parse_typed_time
        self.assertEqual(p("00:00:10:00", 25), 250)
        self.assertEqual(p("1000", 25), 250)
        self.assertEqual(p("1.00", 25), 25)
        self.assertEqual(p("+15", 25, 100), 115)
        self.assertEqual(p("-1.00", 25, 100), 75)
        self.assertEqual(p("90", 30), 90)                       # los campos pueden desbordar
        self.assertEqual(p("12345", 25), (1 * 60 + 23) * 25 + 45)       # 00:01:23:45
        self.assertEqual(p("00;01;00;02", 29.97, 0), 1800)        # drop-frame: 1 min = 1800 fotogramas

    def test_errors(self):
        for bad in ("", "abc", "1:2:3:4:5", "00:xx:00:00"):
            with self.assertRaises(ValueError):
                ml.parse_typed_time(bad, 25)


class ViewHelpersTest(unittest.TestCase):
    def test_safe_rects_centered(self):
        a, t = ml.safe_rects(10, 20, 1000, 500)
        self.assertAlmostEqual(a[0], 10 + 50)
        self.assertAlmostEqual(a[2], 900)
        self.assertAlmostEqual(t[1], 20 + 50)
        self.assertAlmostEqual(t[3], 400)

    def test_loop_range(self):
        self.assertEqual(ml.loop_range(10.0, None, None), (0.0, 10.0))
        self.assertEqual(ml.loop_range(10.0, 2.0, 5.0), (2.0, 5.0))
        self.assertEqual(ml.loop_range(10.0, 2.0, None), (2.0, 10.0))
        self.assertEqual(ml.loop_range(10.0, 8.0, 3.0), (0.0, 10.0))          # rango inválido: toda la secuencia

    def test_still_width(self):
        self.assertEqual(ml.still_width(900, 1.0), 900)
        self.assertEqual(ml.still_width(2000, 1.0), 1280)
        self.assertEqual(ml.still_width(900, 0.25), 225)
        self.assertEqual(ml.still_width(100, 0.125), 160)



class SequenceFrameRate(unittest.TestCase):
    """El visor de Programa enseña las imágenes por segundo de la SECUENCIA (hasta lo que da la pantalla)."""

    def test_display_rate_follows_the_sequence(self):
        from editor.sync_logic import DISPLAY_CAP_HZ, display_rate
        self.assertEqual(display_rate(24.0, 60.0), 24.0)
        self.assertAlmostEqual(display_rate(29.97, 60.0), 29.97)
        self.assertEqual(display_rate(60.0, 60.0), 60.0)
        self.assertEqual(display_rate(120.0, 60.0), 60.0)            # la pantalla no enseña más de 60
        self.assertEqual(display_rate(120.0, 144.0), 120.0)
        self.assertEqual(display_rate(240.0, 240.0), DISPLAY_CAP_HZ)  # tope razonable
        self.assertEqual(display_rate(120.0, 144.0, light=True), 60.0)
        self.assertEqual(display_rate(0, 60.0), 30.0)                # secuencia sin fps válido
        self.assertEqual(display_rate(50.0, 0), 50.0)                # pantalla desconocida: se asume 60 Hz

    def test_tick_is_half_a_frame(self):
        from editor.sync_logic import tick_interval_ms
        self.assertEqual(tick_interval_ms(24.0), 16)                 # nunca más lento que ~60 veces por segundo
        self.assertEqual(tick_interval_ms(60.0), 8)
        self.assertEqual(tick_interval_ms(120.0), 4)
        self.assertEqual(tick_interval_ms(500.0), 4)


class FollowTheAudio(unittest.TestCase):
    def test_small_offsets_are_corrected_gently(self):
        from editor.sync_logic import AUDIO_SYNC_STEP, audio_slew
        self.assertEqual(audio_slew(0.005), 0.0)                 # imperceptible: no se toca
        self.assertEqual(audio_slew(-0.1), -AUDIO_SYNC_STEP)     # el audio va detrás: el reloj espera, poco a poco
        self.assertAlmostEqual(audio_slew(0.02), 0.005)
        self.assertEqual(audio_slew(1.0), 0.0)                   # desfase grande: lo arregla un salto del audio

    def test_nudge_moves_the_clock_without_jumps(self):
        from editor.sync_logic import PlayClock
        now = [10.0]
        clock = PlayClock(lambda: now[0])
        clock.start(2.0)
        now[0] = 11.0
        clock.nudge(-0.008)
        self.assertAlmostEqual(clock.now(), 2.992)


if __name__ == "__main__":
    unittest.main()


class FrameCacheTest(unittest.TestCase):
    def test_lru_and_nearest(self):
        from editor.monitor_logic import FrameCache
        c = FrameCache(3)
        for f in (10, 20, 30):
            c.put(f, 640, b"f%d" % f)
        self.assertEqual(c.get(10, 640), b"f10")            # 10 pasa a ser el más reciente
        c.put(40, 640, b"f40")                               # sale el 20, no el 10
        self.assertIsNone(c.get(20, 640))
        self.assertEqual(c.get(10, 640), b"f10")
        self.assertEqual(c.nearest(33, 640, 5), b"f30")
        self.assertIsNone(c.nearest(33, 640, 2))
        self.assertIsNone(c.nearest(33, 320, 50))            # otro ancho = otro fotograma
        c.clear()
        self.assertEqual(len(c), 0)


class ClockHoldTest(unittest.TestCase):
    def test_hold_freezes_and_release_resumes(self):
        from editor.sync_logic import PlayClock
        now = [100.0]
        c = PlayClock(lambda: now[0])
        c.start(5.0)
        now[0] = 101.0
        c.hold()
        now[0] = 104.0
        self.assertAlmostEqual(c.now(), 6.0)          # congelado en 6 s
        c.release()
        now[0] = 105.0
        self.assertAlmostEqual(c.now(), 7.0)
        c.hold(); c.stop(); self.assertFalse(c.held)
