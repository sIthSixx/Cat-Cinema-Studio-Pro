import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit.plugins import PluginAPI, Upscaler, load_plugins  # noqa: E402

GOOD = '''
from pyedit.plugins import Upscaler
class Up(Upscaler):
    name = "Bueno"
    scales = (2, 4)
    def available(self): return True
class Down(Upscaler):
    name = "Sin GPU"
    def available(self): return False
class Boom(Upscaler):
    name = "Falla"
    def available(self): raise RuntimeError("x")
def register(api):
    api.add_upscaler(Up()); api.add_upscaler(Down()); api.add_upscaler(Boom())
'''


class PluginTests(unittest.TestCase):
    def folder(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, text in files.items():
            Path(tmp.name, name).write_text(text, encoding="utf-8")
        return tmp.name

    def test_loads_and_filters_available(self):
        api = load_plugins([self.folder({"a.py": GOOD})])
        self.assertEqual(set(api.upscalers), {"Bueno", "Sin GPU", "Falla"})
        self.assertEqual([u.name for u in api.available_upscalers()], ["Bueno"])   # el que lanza no cuenta

    def test_broken_plugins_never_stop_loading(self):
        d = self.folder({"a_roto.py": "raise RuntimeError('boom')", "b_sin_register.py": "x = 1",
                         "c_ok.py": GOOD, "_oculto.py": GOOD, "notas.txt": "hola"})
        api = load_plugins([d, "/no/existe", ""])
        self.assertIn("Bueno", api.upscalers)                       # c_ok se cargó pese a los otros
        self.assertEqual(len(api.upscalers), 3)                     # _oculto.py se ignora (mismos nombres, no duplica)

    def test_register_validation(self):
        api = PluginAPI()
        with self.assertRaises(TypeError):
            api.add_upscaler(object())
        bad = Upscaler()
        bad.name = ""
        with self.assertRaises(ValueError):
            api.add_upscaler(bad)

    def test_example_plugin_is_inert_and_importable(self):
        root = Path(__file__).resolve().parent.parent / "plugins"
        self.assertEqual(load_plugins([str(root)]).upscalers, {})   # el ejemplo empieza por «_»: no se carga


if __name__ == "__main__":
    unittest.main()
