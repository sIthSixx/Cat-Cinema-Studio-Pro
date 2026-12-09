import json
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

BS = chr(92)                 # barra invertida (rutas de Windows)

from editor.controller import Controller  # noqa: E402
from pyedit import Project, interchange as ix  # noqa: E402
from pyedit.project import TClip  # noqa: E402


class TimecodeTest(unittest.TestCase):
    def test_roundtrip_every_rate(self):
        for fps in (23.976, 24, 25, 29.97, 30, 50, 59.94, 60):
            for f in (0, 1, 23, 1799, 1800, 1801, 17981, 17982, 17983, 107891, 107892, 215784, 432000):
                self.assertEqual(ix.parse_timecode(ix.timecode(f, fps), fps), f, (fps, f))

    def test_known_drop_frame_values(self):
        self.assertEqual(ix.timecode(1800, 29.97), "00:01:00;02")
        self.assertEqual(ix.timecode(17982, 29.97), "00:10:00;00")
        self.assertEqual(ix.timecode(1800, 30), "00:01:00:00")
        self.assertEqual(ix.timecode(90, 25), "00:00:03:15")

    def test_bad_timecode(self):
        with self.assertRaises(ValueError):
            ix.parse_timecode("1:2", 25)


def sample_project():
    p = Project(width=640, height=360, fps=25)
    p.name = "Prueba"
    p.clips.append(TClip("a", "video", 0, 0.0, "/media/clip uno.mp4", 2.0, 6.0, 20.0, name="clip uno.mp4"))
    p.clips.append(TClip("b", "video", 0, 4.0, "/media/dos.mp4", 0.0, 3.0, 10.0, name="dos.mp4",
                         trans_in={"type": "dissolve", "dur": 0.5}))
    p.clips.append(TClip("c", "video", 0, 9.0, "/media/dos.mp4", 1.0, 3.0, 10.0, speed=2.0, name="dos.mp4"))
    p.clips.append(TClip("m", "audio", 3, 0.0, "/media/musica.wav", 0.0, 8.0, 30.0, name="musica.wav"))
    p.add_marker(1.0, "uno")
    return p


class EdlTest(unittest.TestCase):
    def test_export_structure(self):
        text = ix.to_edl(sample_project(), track=0)
        self.assertIn("TITLE: Prueba", text)
        self.assertIn("FCM: NON-DROP FRAME", text)
        first = [l for l in text.splitlines() if l.startswith("001")][0]
        self.assertIn("CLIPUNO", first)
        self.assertIn("00:00:02:00 00:00:06:00 01:00:00:00 01:00:04:00", first)
        self.assertIn("* SOURCE FILE: /media/clip uno.mp4", text)
        self.assertIn(" D    012 ", text)                                      # 0,5 s a 25 fps = 12 fotogramas (redondeo a par)
        self.assertIn("M2   DOS", text)

    def test_only_the_asked_track_and_audio_when_all(self):
        p = sample_project()
        self.assertNotIn(" AA ", ix.to_edl(p, track=0))
        self.assertIn(" AA ", ix.to_edl(p))

    def test_roundtrip(self):
        p = sample_project()
        items = ix.parse_edl(ix.to_edl(p, track=0), p.fps)
        self.assertEqual(len(items), 3)
        a, b, c = items
        self.assertEqual((a["start"], a["dur"], a["src_in"]), (0.0, 4.0, 2.0))
        self.assertEqual(a["path"], "/media/clip uno.mp4")
        self.assertEqual(a["kind"], "video")
        self.assertAlmostEqual(b["dissolve"], 0.48, places=2)
        self.assertEqual((b["start"], b["dur"]), (4.0, 3.0))
        self.assertEqual(c["speed"], 2.0)
        self.assertEqual(c["dur"], 1.0)

    def test_parse_foreign_edl_with_drop_frame(self):
        edl = ("TITLE: X\nFCM: DROP FRAME\n\n"
               "001  A001     V     C        00:00:10:00 00:00:12:00 01:00:00:00 01:00:02:00\n"
               "* FROM CLIP NAME: toma 1\n"
               "002  A002     B     C        00:00:00:00 00:00:01:15 01:00:02:00 01:00:03:15\n")
        items = ix.parse_edl(edl, 29.97)
        self.assertEqual([i["name"] for i in items], ["toma 1", "A002"])
        self.assertEqual(items[1]["both"], True)
        self.assertAlmostEqual(items[1]["start"], 2 * 30 / 29.97, places=3)

    def test_garbage_gives_nothing(self):
        self.assertEqual(ix.parse_edl("hola\nmundo", 25), [])


class OtioTest(unittest.TestCase):
    def test_structure(self):
        doc = ix.to_otio(sample_project())
        self.assertEqual(doc["OTIO_SCHEMA"], "Timeline.1")
        tracks = doc["tracks"]["children"]
        self.assertEqual([t["kind"] for t in tracks], ["Video", "Audio"])
        kinds = [c["OTIO_SCHEMA"] for c in tracks[0]["children"]]
        self.assertEqual(kinds, ["Clip.2", "Transition.1", "Clip.2", "Gap.1", "Clip.2"])
        clip = tracks[0]["children"][0]
        self.assertEqual(clip["source_range"]["start_time"]["value"], 50.0)
        self.assertEqual(clip["source_range"]["duration"]["value"], 100.0)
        url = clip["media_references"]["DEFAULT_MEDIA"]["target_url"]
        self.assertTrue(url.startswith("file:///") and "/media/clip%20uno" in url, url)     # en Windows lleva la unidad
        self.assertEqual(tracks[0]["children"][4]["effects"][0]["time_scalar"], 2.0)
        self.assertEqual(len(doc["tracks"]["markers"]), 1)
        json.dumps(doc)

    def test_roundtrip(self):
        p = sample_project()
        items = ix.from_otio(json.loads(json.dumps(ix.to_otio(p))))
        video = [i for i in items if i["kind"] == "video"]
        self.assertEqual([(i["start"], i["dur"]) for i in video], [(0.0, 4.0), (4.0, 3.0), (9.0, 1.0)])
        self.assertEqual(video[0]["path"], os.path.abspath("/media/clip uno.mp4"))
        self.assertEqual(video[0]["src_in"], 2.0)
        self.assertEqual(video[1]["dissolve"], 0.48)
        self.assertEqual(video[2]["speed"], 2.0)
        self.assertEqual([i["kind"] for i in items if i["kind"] == "audio"], ["audio"])

    def test_not_otio(self):
        with self.assertRaises(ValueError):
            ix.from_otio({"hola": 1})
        with self.assertRaises(ValueError):
            ix.from_otio("[]")

    def test_windows_url(self):
        self.assertEqual(ix._path_of("file:///C:/Videos/a%20b.mp4").replace(BS, "/"), "C:/Videos/a b.mp4")


class XmlTest(unittest.TestCase):
    def test_parses_and_has_the_sequence(self):
        text = ix.to_fcp7_xml(sample_project())
        root = ET.fromstring(text.split("\n", 2)[2])
        self.assertEqual(root.tag, "xmeml")
        self.assertEqual(root.find("sequence/name").text, "Prueba")
        items = root.findall("sequence/media/video/track/clipitem")
        self.assertEqual(len(items), 3)
        self.assertEqual((items[0].find("start").text, items[0].find("end").text, items[0].find("in").text), ("0", "100", "50"))
        self.assertEqual(len(root.findall("sequence/media/video/track/transitionitem")), 1)
        files = [f for f in root.iter("file") if f.find("name") is not None]
        self.assertEqual(len(files), 3)                                         # clip uno, dos, musica (dos solo una vez)
        self.assertEqual(root.find("sequence/media/video/format/samplecharacteristics/width").text, "640")
        self.assertEqual(len(root.findall("sequence/media/audio/track/clipitem")), 1)


class ImportIntoProjectTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.clip = os.path.join(cls.tmp.name, "toma.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25",
                        "-f", "lavfi", "-i", "sine=frequency=440", "-t", "6", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-shortest", cls.clip], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_otio_import_places_clips_and_reports_missing(self):
        items = [{"kind": "video", "both": False, "track_name": "V1", "start": 0.0, "dur": 2.0, "src_in": 1.0,
                  "name": "toma.mp4", "path": self.clip, "reel": "", "speed": 1.0, "dissolve": 0.0},
                 {"kind": "video", "both": False, "track_name": "V1", "start": 2.0, "dur": 1.0, "src_in": 0.0,
                  "name": "toma.mp4", "path": "/no/existe/toma.mp4", "reel": "", "speed": 2.0, "dissolve": 0.4},
                 {"kind": "video", "both": False, "track_name": "V1", "start": 5.0, "dur": 1.0, "src_in": 0.0,
                  "name": "perdido.mov", "path": "/no/existe/perdido.mov", "reel": "", "speed": 1.0, "dissolve": 0.0}]
        c = Controller()
        placed, missing = c.import_timeline_items(items, [self.tmp.name])
        self.assertEqual(placed, 2)
        self.assertEqual(missing, ["perdido.mov"])
        clips = sorted(c.project.clips, key=lambda k: k.start)
        self.assertEqual([k.kind for k in clips], ["video", "video"])
        self.assertAlmostEqual(clips[0].src_in, 1.0)
        self.assertAlmostEqual(clips[0].duration, 2.0)
        self.assertAlmostEqual(clips[1].speed, 2.0)
        self.assertAlmostEqual(clips[1].duration, 1.0, places=2)
        self.assertEqual(clips[1].trans_in.get("type"), "dissolve")
        c.undo()
        self.assertEqual(c.project.clips, [])

    def test_export_then_import_edl_with_media_in_the_project(self):
        c = Controller()
        c.insert_media(self.clip, 0, 0.0, 0.5, 2.5)
        c.insert_media(self.clip, 0, 2.0, 3.0, 5.0)
        text = ix.to_edl(c.project, track=0)
        items = ix.parse_edl(text, c.project.fps)
        d = Controller()
        placed, missing = d.import_timeline_items(items, [self.tmp.name])
        self.assertEqual(missing, [])
        self.assertEqual(sorted(round(k.start, 2) for k in d.project.clips if k.kind == "video"), [0.0, 2.0])
        self.assertEqual(sorted(round(k.src_in, 2) for k in d.project.clips if k.kind == "video"), [0.5, 3.0])


if __name__ == "__main__":
    unittest.main()
