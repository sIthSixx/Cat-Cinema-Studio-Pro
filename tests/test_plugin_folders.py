"""Plugins de la comunidad (carpeta con plugin.json + main.py): descubrir, errores del manifiesto, cargar, deshacer
lo registrado si falla, apagar, plantilla de ejemplo y comandos que llaman al editor."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.command_api import CommandAPI  # noqa: E402
from editor.controller import Controller  # noqa: E402
from pyedit import plugins as pl  # noqa: E402


def make(parent, pid, code, **manifest):
    folder = os.path.join(parent, pid)
    os.makedirs(folder)
    data = {"id": pid, "name": pid.title(), "version": "1.0.0", "entry": "main.py", "api": 1}
    data.update(manifest)
    with open(os.path.join(folder, "plugin.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    with open(os.path.join(folder, "main.py"), "w", encoding="utf-8") as fh:
        fh.write(code)
    return folder


GOOD = '''
def register(cat):
    cat.add_tool("Marcar", lambda cat: cat.call("add_marker", time=1.0, name="hola"))
    cat.add_command("dos", "Devuelve 2", {}, lambda cat: 2)
'''
BROKEN = '''
def register(cat):
    cat.add_tool("Antes del fallo", lambda cat: None)
    cat.add_command("x", "x", {}, lambda cat: 1)
    raise RuntimeError("roto a propósito")
'''


class PluginFoldersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.api = pl.PluginAPI(CommandAPI(Controller()))

    def tearDown(self):
        self.tmp.cleanup()

    def test_manifest_errors_are_listed_not_loaded(self):
        make(self.dir, "bueno", GOOD)
        make(self.dir, "otra-api", GOOD, api=99)
        make(self.dir, "fuera", GOOD, entry="../evil.py")
        os.makedirs(os.path.join(self.dir, "sin-manifiesto"))
        bad = os.path.join(self.dir, "json-roto")
        os.makedirs(bad)
        Path(bad, "plugin.json").write_text("{nope", encoding="utf-8")
        found = {p.folder.rsplit(os.sep, 1)[-1]: p for p in pl.discover([self.dir])}
        self.assertTrue(found["bueno"].ok)
        for k in ("otra-api", "fuera", "sin-manifiesto", "json-roto"):
            self.assertFalse(found[k].ok, k)
        loaded = pl.load_enabled([self.dir], list(found), self.api)
        self.assertEqual([p.id for p in loaded if p.loaded], ["bueno"])

    def test_tools_and_commands(self):
        make(self.dir, "bueno", GOOD)
        [info] = pl.load_enabled([self.dir], ["bueno"], self.api)
        self.assertTrue(info.loaded)
        [tool] = self.api.tools_of("bueno")
        tool.callback()
        self.assertEqual(self.api.commands.call("get_project")["markers"][0]["name"], "hola")
        self.assertEqual(self.api.commands.call("bueno.dos"), 2)
        pl.unload_plugin(info, self.api)
        self.assertEqual(self.api.tools, [])
        self.assertNotIn("bueno.dos", self.api.commands.commands)

    def test_disabled_plugins_do_not_run(self):
        make(self.dir, "bueno", GOOD)
        [info] = pl.load_enabled([self.dir], [], self.api)
        self.assertFalse(info.loaded)
        self.assertEqual(self.api.tools, [])

    def test_failed_register_is_rolled_back(self):
        make(self.dir, "roto", BROKEN)
        [info] = pl.load_enabled([self.dir], ["roto"], self.api)
        self.assertFalse(info.loaded)
        self.assertIn("roto a propósito", info.error)
        self.assertEqual(self.api.tools, [])
        self.assertNotIn("roto.x", self.api.commands.commands)

    def test_template_works(self):
        folder = pl.create_template(self.dir, "mi-plugin", "Mi plugin", "Yo")
        self.assertTrue(pl.read_manifest(folder).ok)
        [info] = pl.load_enabled([self.dir], ["mi-plugin"], self.api)
        self.assertTrue(info.loaded, info.error)
        self.assertEqual(self.api.commands.call("mi-plugin.contar_clips"), 0)
        with self.assertRaises(FileExistsError):
            pl.create_template(self.dir, "mi-plugin", "otra vez")
        with self.assertRaises(ValueError):
            pl.create_template(self.dir, "Mal Nombre", "x")

    def test_plugin_settings(self):
        make(self.dir, "bueno", GOOD)
        info = pl.read_manifest(os.path.join(self.dir, "bueno"))
        cat = pl.PluginContext(self.api, info)
        self.assertEqual(cat.settings(), {})
        cat.save_settings({"a": 1})
        self.assertEqual(cat.settings(), {"a": 1})


if __name__ == "__main__":
    unittest.main()
