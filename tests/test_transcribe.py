"""Subtítulos automáticos: de frases con tiempos a subtítulos legibles; filtros contra lo que la red se inventa; y,
con los modelos instalados, que la red escuche sin escribir nada sobre ruido o tonos."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import subtitler, transcribe  # noqa: E402
from pyedit.transcribe import Segment  # noqa: E402

try:
    import numpy as np
except ImportError:                                    # noqa: BLE001
    np = None


class Pieces(unittest.TestCase):
    def test_respects_the_limit_and_keeps_every_word(self):
        text = ("Estaba probando el nuevo Final Fantasy 7 clásico en Steam cuando me cayó una carta normal de "
                "Aerith, pero justo después me cayó otra.")
        for limit in (20, 42, 84):
            parts = subtitler.pieces(text, limit)
            self.assertTrue(all(len(p) <= limit for p in parts), parts)
            self.assertEqual(" ".join(parts).split(), text.split())

    def test_cuts_at_punctuation_first(self):
        parts = subtitler.pieces("Hola a todos, hoy probamos algo nuevo. Vamos allá.", 42)
        self.assertEqual(parts[0], "Hola a todos, hoy probamos algo nuevo.")

    def test_no_line_ends_on_a_weak_word_and_names_stay_together(self):
        parts = subtitler.pieces("Estaba probando el nuevo Final Fantasy 7 clásico en Steam", 20)
        self.assertIn("Final Fantasy 7", parts)
        for p in parts[:-1]:
            self.assertNotIn(p.split()[-1].lower(), ("el", "de", "en", "la", "a"), parts)

    def test_wrap_balances_two_lines(self):
        out = subtitler.wrap("Vi had become the most dangerous mercenary in Night City,", 42, 2)
        a, b = out.split("\n")
        self.assertLessEqual(max(len(a), len(b)), 42)
        self.assertLess(abs(len(a) - len(b)), 15)


class Build(unittest.TestCase):
    def test_times_cover_the_phrase_without_overlap(self):
        segs = [Segment(0.0, 9.0, "Una frase bastante larga que no cabe en un solo subtítulo y que hay que partir "
                                  "en varios trozos para poder leerla bien."),
                Segment(9.0, 9.3, "Sí.")]
        cues = subtitler.build(segs, [(0.0, 9.3)], "normal")
        self.assertGreater(len(cues), 1)
        self.assertAlmostEqual(cues[0][0], 0.0)
        for (a0, a1, _), (b0, _, _) in zip(cues, cues[1:]):
            self.assertLessEqual(a1, b0 + 1e-6)
            self.assertLess(a0, a1)
        self.assertTrue(all(b - a <= 6.0 + 1e-6 for a, b, _ in cues))

    def test_short_cues_get_reading_time_if_there_is_room(self):
        cues = subtitler.build([Segment(1.0, 1.2, "Hola."), Segment(5.0, 6.0, "Adiós.")], [], "normal")
        self.assertGreaterEqual(cues[0][1] - cues[0][0], 0.9 - 1e-6)

    def test_cut_moves_to_a_real_pause(self):
        seg = Segment(0.0, 4.0, "primera parte del texto que se dice, segunda parte del texto que sigue")
        cues = subtitler.build([seg], [(0.0, 1.7), (2.3, 4.0)], "corto")
        self.assertTrue(any(abs(b - 2.0) < 1e-6 for _, b, _ in cues), cues)

    def test_offset_moves_everything(self):
        cues = subtitler.build([Segment(0.0, 1.0, "Hola.")], [], "normal", offset=10.0)
        self.assertAlmostEqual(cues[0][0], 10.0)

    def test_marks_without_words_are_not_subtitles(self):
        segs = [Segment(0.0, 5.0, "."), Segment(5.0, 6.0, " ... "), Segment(6.0, 7.0, "♪"),
                Segment(7.0, 8.0, "¡Sí!"), Segment(8.0, 9.0, "2077")]
        self.assertEqual([c[2] for c in subtitler.build(segs, [], "normal")], ["¡Sí!", "2077"])


class Decoding(unittest.TestCase):
    TS0 = 50365

    def test_segments_closed_and_open(self):
        t = self.TS0
        toks = [t, 100, 101, t + 50, t + 50, 102, t + 120, t + 130, 103]
        segs = transcribe._segments(toks, 28.0, t)
        self.assertEqual([(s[0], s[1], s[3]) for s in segs], [(0.0, 1.0, True), (1.0, 2.4, True), (2.6, 28.0, False)])

    def test_looping_is_detected(self):
        self.assertTrue(transcribe._looping([1, 2, 3, 4, 5, 6] * 3, self.TS0))
        self.assertFalse(transcribe._looping(list(range(30)), self.TS0))

    def test_repeated_short_phrases_collapse(self):
        segs = [Segment(i * 0.5, i * 0.5 + 0.5, "bueno") for i in range(10)] + [Segment(6.0, 7.0, "y otra cosa")]
        out = transcribe._drop_repeats(segs)
        self.assertLessEqual(len([s for s in out if s.text == "bueno"]), 2)
        self.assertEqual(out[-1].text, "y otra cosa")

    def test_phantom_phrases(self):
        speech = [(0.0, 10.0)]
        self.assertTrue(transcribe._phantom(Segment(10.1, 10.4, "Gracias."), speech))
        self.assertTrue(transcribe._phantom(Segment(20.0, 22.0, "Esto no se dijo."), speech))
        self.assertFalse(transcribe._phantom(Segment(2.0, 4.0, "Comenta tu teoría y suscríbete."), speech))
        self.assertTrue(transcribe._phantom(Segment(0.0, 29.0, "Let's go."), None))      # canción instrumental
        self.assertFalse(transcribe._phantom(Segment(0.0, 3.0, "Running on fumes and energy drinks"), None))

    def test_chunks_group_close_speech(self):
        blocks = transcribe.chunks_for([(0.0, 5.0), (6.0, 10.0), (40.0, 45.0), (45.5, 100.0)])
        self.assertEqual(blocks[0], (0.0, 10.0))
        self.assertEqual(blocks[-1], (45.5, 100.0))          # un tramo largo queda entero: se escucha por partes


@unittest.skipIf(np is None, "sin numpy")
class Audio(unittest.TestCase):
    def test_mel_shape_and_filters(self):
        for n in (80, 128):
            mel = transcribe.log_mel(np.zeros(16000, np.float32), n)
            self.assertEqual(mel.shape, (1, n, 3000))
            self.assertTrue((transcribe._mel_filters(n).sum(axis=1) > 0).all())

    def test_tokenizer_bytes_roundtrip(self):
        dec = transcribe._byte_decoder()
        self.assertEqual(len(set(dec.values())), 256)


@unittest.skipUnless(transcribe.available(), "Cat AI no tiene la red de voz (catai/voice)")
class WithModels(unittest.TestCase):
    def test_silence_and_tones_give_no_subtitles(self):
        sr = transcribe.SR
        t = np.arange(sr * 4) / sr
        try:
            for audio in (np.zeros(sr * 4, np.float32), (0.1 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)):
                self.assertEqual(transcribe.transcribe_audio(audio, "es", lyrics=False).segments, [])
        finally:
            transcribe.release()


if __name__ == "__main__":
    unittest.main()
