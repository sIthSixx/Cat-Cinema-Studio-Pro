import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import text_logic as tl  # noqa: E402
from pyedit import Project, srt  # noqa: E402


class SrtExportTest(unittest.TestCase):
    def test_time_format(self):
        self.assertEqual(srt.format_time(0), "00:00:00,000")
        self.assertEqual(srt.format_time(3661.5), "01:01:01,500")
        self.assertEqual(srt.format_time(-4), "00:00:00,000")

    def test_roundtrip_through_the_parser(self):
        cues = [(1.0, 2.5, "Hola"), (3.0, 4.25, "Dos\nlíneas"), (0.2, 0.9, "Primero")]
        text = srt.to_srt(cues)
        self.assertTrue(text.startswith("1\n00:00:00,200 --> 00:00:00,900\nPrimero"))
        back = srt.parse_srt(text)
        self.assertEqual(back, sorted(cues))

    def test_empty_and_invalid_cues_are_dropped(self):
        self.assertEqual(srt.to_srt([(1, 2, "  "), (3, 3, "x")]), "")

    def test_save_srt_writes_utf8(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.srt")
            self.assertEqual(srt.save_srt(path, [(0, 1, "Canción ñ")]), 1)
            self.assertEqual(srt.load_srt(path), [(0.0, 1.0, "Canción ñ")])


class VttTest(unittest.TestCase):
    def test_roundtrip_and_short_times(self):
        cues = [(1.0, 2.5, "Hola"), (3.0, 4.25, "Dos\nlíneas")]
        text = srt.to_vtt(cues)
        self.assertTrue(text.startswith("WEBVTT\n"))
        self.assertIn("00:00:01.000 --> 00:00:02.500", text)
        self.assertEqual(srt.parse_vtt(text), cues)
        short = "WEBVTT\n\nNOTE algo\n\nid1\n01:02.500 --> 01:04.000 align:start\n<c.x>Hola</c>\n"
        self.assertEqual(srt.parse_vtt(short), [(62.5, 64.0, "Hola")])

    def test_files_by_extension(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("a.vtt", "a.srt"):
                path = os.path.join(d, name)
                self.assertEqual(srt.save_subtitles(path, [(0, 1, "Canción ñ")]), 1)
                self.assertEqual(srt.load_subtitles(path), [(0.0, 1.0, "Canción ñ")])
            self.assertTrue(open(os.path.join(d, "a.vtt"), encoding="utf-8").read().startswith("WEBVTT"))


class TextLogicTest(unittest.TestCase):
    def test_cues_in_order_and_export(self):
        p = Project()
        p.add_text(5.0, 2.0, "segundo")
        p.add_text(1.0, 2.0, "primero")
        rows = tl.cues(p)
        self.assertEqual([r[3] for r in rows], ["primero", "segundo"])
        self.assertEqual(srt.parse_srt(tl.to_srt(p)), [(1.0, 3.0, "primero"), (5.0, 7.0, "segundo")])
        self.assertEqual(tl.summary(p), "2 textos en la secuencia.")
        self.assertEqual(tl.summary(Project()), "Sin textos en la secuencia.")

    def test_clock(self):
        self.assertEqual(tl.clock(75.25), "1:15.250")


if __name__ == "__main__":
    unittest.main()
