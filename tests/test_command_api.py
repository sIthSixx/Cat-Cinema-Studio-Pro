"""La API de comandos (la que usan los agentes de IA y los plugins): descripción en JSON Schema, validación de
argumentos, edición real de un proyecto con un paso de deshacer por comando, render y fotograma."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.command_api import Command, CommandAPI, CommandError  # noqa: E402
from editor.controller import Controller  # noqa: E402
from pyedit import probe  # noqa: E402


def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


class CommandApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.dir = d
        ff("-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=4", "-f", "lavfi", "-i",
           "sine=frequency=440:duration=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(d / "a.mp4"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def api(self):
        c = Controller()
        c.auto_sequence = True
        return CommandAPI(c)

    def test_describe_is_valid_json_schema(self):
        api = self.api()
        desc = api.describe()
        json.dumps(desc)                                            # todo serializable
        names = {d["name"] for d in desc}
        for n in ("get_project", "insert_clip", "split", "add_text", "render", "auto_subtitles"):
            self.assertIn(n, names)
        for d in desc:
            self.assertEqual(d["input_schema"]["type"], "object")
            self.assertTrue(d["description"])

    def test_argument_validation(self):
        api = self.api()
        with self.assertRaises(CommandError):
            api.call("nope")
        with self.assertRaises(CommandError):
            api.call("insert_clip", {})
        with self.assertRaises(CommandError):
            api.call("insert_clip", {"path": "x.mp4", "bad": 1})
        with self.assertRaises(CommandError):
            api.call("insert_clip", {"path": str(self.dir / "no-existe.mp4")})

    def test_edit_a_project(self):
        api = self.api()
        a = str(self.dir / "a.mp4")
        ids = api.call("insert_clip", {"path": a, "start": 0})
        self.assertEqual(len(ids), 2)
        info = api.call("get_project")
        self.assertEqual((info["width"], info["height"]), (320, 180))
        self.assertAlmostEqual(info["duration"], 4.0, delta=0.1)
        api.call("split", {"time": 2.0})
        self.assertEqual(len(api.call("get_project")["clips"]), 4)
        api.call("undo")
        self.assertEqual(len(api.call("get_project")["clips"]), 2)
        t = api.call("add_text", {"text": "Hola", "start": 0.5, "duration": 1.0, "pop": True})
        self.assertEqual(t["animation"]["type"], "pop")
        api.call("set_clip", {"id": t["id"], "text": "Adiós", "color": "yellow"})
        self.assertEqual(api.clip(t["id"]).text, "Adiós")
        vid = next(i for i in ids if api.clip(i).kind == "video")
        api.call("add_effect", {"ids": [vid], "effect": "bw"} if api.c.project and _has("bw") else
                 {"ids": [vid], "effect": _any_video_effect()})
        self.assertTrue(api.clip(vid).effects)
        api.call("set_transition", {"ids": [vid], "type": "dip", "side": "in", "duration": 0.5})
        api.call("add_marker", {"time": 1.0, "name": "Aquí"})
        self.assertEqual(api.call("get_project")["markers"][0]["name"], "Aquí")
        api.call("make_vertical", {})
        self.assertEqual(api.call("get_project")["height"], 1920)
        out = str(self.dir / "out.mp4")
        api.call("render", {"path": out, "start": 0, "end": 1, "quality": "draft"})
        self.assertAlmostEqual(probe(out).duration, 1.0, delta=0.15)
        frame = api.call("get_frame", {"time": 0.5, "path": str(self.dir / "f.png"), "width": 180})
        self.assertTrue(os.path.getsize(frame["path"]) > 100)
        saved = api.call("save_project", {"path": str(self.dir / "p.ccsp")})
        self.assertTrue(os.path.isfile(saved))

    def test_main_thread_runner_is_used(self):
        calls = []
        api = CommandAPI(Controller(), main=lambda fn: calls.append(1) or fn())
        api.call("get_project")
        self.assertEqual(calls, [1])

    def test_plugins_can_add_commands(self):
        api = self.api()
        api.add(Command("demo.hello", "Says hello.", {"name": {"type": "string"}}, ["name"],
                        lambda api, name: f"hola {name}"))
        self.assertEqual(api.call("demo.hello", {"name": "gato"}), "hola gato")
        with self.assertRaises(ValueError):
            api.add(Command("get_project", "dup", fn=lambda api: 0))


def _has(t):
    from pyedit import effects
    d = effects.get(t)
    return d is not None and effects.usable(d)


def _any_video_effect():
    from pyedit import effects
    return next(d.type for d in effects.defs_for("video") if effects.usable(d) and not d.unique)


if __name__ == "__main__":
    unittest.main()
