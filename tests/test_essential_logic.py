import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from editor import essential_logic as es  # noqa: E402
from editor.controller import Controller  # noqa: E402
from pyedit import effects  # noqa: E402
from pyedit.project import Project, TClip, build_render_command  # noqa: E402


class EssentialTest(unittest.TestCase):
    def setUp(self):
        self.c = Controller()
        self.c.project.clips.append(TClip(id="a", kind="audio", track=3, start=0, path="a.wav", src_in=0, src_out=2, src_len=2))

    def test_every_tag_builds_valid_audio_effects(self):
        for tag in es.DEFAULTS:
            for e in es.build_entries(es.DEFAULTS[tag]):
                self.assertEqual(effects.get(e["type"]).media, "audio")
                effects.resolved(e)

    def test_apply_replaces_only_managed_and_roundtrips_settings(self):
        self.c.project.fx_edit("a", "add", type="audio_echo")                        # efecto del usuario
        n = es.apply(self.c, "a", "dialogue")
        types = [e["type"] for e in self.c.project.clip("a").effects]
        self.assertEqual(len(types), n + 1)
        self.assertEqual(types[-1], "audio_echo")
        tag, settings = es.current(self.c.project.clip("a"))
        self.assertEqual((tag, settings["noise"]), ("dialogue", 35.0))
        es.apply(self.c, "a", "dialogue", {"noise": 0.0, "hum": True, "hum_freq": "60"})
        types = [e["type"] for e in self.c.project.clip("a").effects]
        self.assertNotIn("audio_denoise", types)
        self.assertIn("audio_hum", types)
        self.assertEqual(types.count("audio_echo"), 1)
        es.clear(self.c, "a")
        self.assertEqual([e["type"] for e in self.c.project.clip("a").effects], ["audio_echo"])
        self.c.undo()
        self.assertEqual(es.current(self.c.project.clip("a"))[0], "dialogue")
        with self.assertRaises(KeyError):
            es.apply(self.c, "a", "nope")
        self.c.project.clips.append(TClip(id="v", kind="video", track=0, start=0, path="v.mp4", src_out=1))
        with self.assertRaises(ValueError):
            es.apply(self.c, "v", "music")

    def test_split_keeps_the_package_in_both_halves(self):
        es.apply(self.c, "a", "music")
        self.c.project.split(1.0)
        halves = [c for c in self.c.project.clips if c.kind == "audio"]
        self.assertTrue(all(es.managed(h) for h in halves))

    def test_renders_with_the_package(self):
        d = tempfile.mkdtemp()
        wav = os.path.join(d, "t.wav")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", wav], check=True)
        p = Project(width=64, height=36, fps=25)
        p.clips.append(TClip(id="a", kind="audio", track=3, start=0, path=wav, src_in=0, src_out=2, src_len=2))
        ctl = Controller()
        ctl.project = p
        es.apply(ctl, "a", "dialogue", {"hum": True})
        out = os.path.join(d, "o.mp4")
        cmd, _ = build_render_command(p, out, d)
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=d)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])


if __name__ == "__main__":
    unittest.main()
