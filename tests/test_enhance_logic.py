"""Presets de exportación, preferencias globales y rango de exportación (sin Qt)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import enhance_logic as el  # noqa: E402
from editor.studio_state import Settings  # noqa: E402
from pyedit.enhance import EnhanceSettings, models  # noqa: E402


class Presets(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = el.ExportPresetStore(os.path.join(self.tmp.name, "presets.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_builtins_always_listed_first_and_valid(self):
        names = self.store.names()
        self.assertEqual(names[:len(el.BUILTIN_PRESETS)], list(el.BUILTIN_PRESETS))
        for n in el.BUILTIN_PRESETS:
            got = self.store.get(n)
            self.assertIn(got["quality"], el.QUALITY_PRESETS)
            self.assertIsInstance(EnhanceSettings.from_dict(got["enhance"]), EnhanceSettings)

    def test_save_load_delete_round_trip(self):
        es = EnhanceSettings(enabled=True, engine="classic", target="2K", sharp=33).normalized()
        name = self.store.save("  Mi   preset  ", "Alta calidad (H.264)", es, "MKV (.mkv) — Matroska")
        self.assertEqual(name, "Mi preset")
        got = self.store.get("Mi preset")
        self.assertEqual(got["enhance"]["sharp"], 33)
        self.assertEqual(got["enhance"]["target"], "2K")
        self.assertIn("Mi preset", self.store.names())
        self.assertTrue(self.store.delete("Mi preset"))
        self.assertIsNone(self.store.get("Mi preset"))
        self.assertFalse(self.store.delete("Mi preset"))

    def test_builtins_are_protected(self):
        builtin = el.BUILTIN_PRESETS and next(iter(el.BUILTIN_PRESETS))
        with self.assertRaises(ValueError):
            self.store.save(builtin, "x", EnhanceSettings())
        with self.assertRaises(ValueError):
            self.store.save("   ", "x", EnhanceSettings())
        self.assertFalse(self.store.delete(builtin))

    def test_corrupted_file_and_bad_values_are_tolerated(self):
        Path(self.store.path).write_text("{no es json", encoding="utf-8")
        self.assertEqual(self.store.names(), list(el.BUILTIN_PRESETS))
        Path(self.store.path).write_text('{"X": {"quality": "inventada", "enhance": {"target": "9K"}}, "Y": 5}',
                                         encoding="utf-8")
        got = self.store.get("X")
        self.assertEqual(got["quality"], el.DEFAULT_PRESET)
        self.assertEqual(got["enhance"]["target"], "4K")
        self.assertNotIn("Y", self.store.names())


class GlobalPrefs(unittest.TestCase):
    def test_store_and_reload_global_prefs(self):
        with tempfile.TemporaryDirectory() as d:
            s = Settings(os.path.join(d, "s.json"))
            es = EnhanceSettings(enabled=True, engine="classic", power="Eco", temp_limit=78, beep=False).normalized()
            el.store_global_prefs(s, es)
            s.save()
            again = el.global_prefs(Settings(os.path.join(d, "s.json")))
            self.assertEqual((again.engine, again.power, again.temp_limit, again.beep), ("classic", "Eco", 78, False))
            self.assertFalse(again.enabled)                    # la mejora arranca desactivada en cada exportación

    def test_default_prefs_without_saved_values(self):
        with tempfile.TemporaryDirectory() as d:
            es = el.global_prefs(Settings(os.path.join(d, "none.json")))
            self.assertEqual(es.engine, EnhanceSettings().engine)
            self.assertFalse(es.enabled)

    def test_weight_folders_include_chosen_one_first(self):
        with tempfile.TemporaryDirectory() as d:
            s = Settings(os.path.join(d, "s.json"))
            s.set("enhance_weights_dir", os.path.join(d, "mis_pesos"))
            folders = el.apply_weight_folders(s, d)
            try:
                self.assertEqual(folders[0], os.path.join(d, "mis_pesos"))
                Path(d, "mis_pesos").mkdir()
                Path(d, "mis_pesos", "mi_modelo.onnx").write_bytes(b"x")
                self.assertIsNotNone(models.local_model_path("mi_modelo.onnx"))
            finally:
                models.set_weight_folders([])

    def test_environment_text_is_honest(self):
        text = el.environment_text(EnhanceSettings(engine="classic"))
        self.assertIn("clásico", text)
        ai = el.environment_text(EnhanceSettings(engine="ai"))
        self.assertTrue(ai.startswith("✔") or ai.startswith("✖"))


class Range(unittest.TestCase):
    def test_parse_clock(self):
        cases = {"90": 90.0, "1:30": 90.0, "1:02:03": 3723.0, "0:00:01.5": 1.5, " 2,5 ": 2.5}
        for text, want in cases.items():
            self.assertAlmostEqual(el.parse_clock(text), want, msg=text)
        for bad in ("", "abc", "1:75", "1:2:3:4", "-5"):
            self.assertIsNone(el.parse_clock(bad), bad)

    def test_format_round_trip(self):
        for t in (0.0, 1.5, 59.999, 61.25, 3723.5):
            self.assertAlmostEqual(el.parse_clock(el.format_clock(t)), t, places=3)

    def test_resolve_modes(self):
        self.assertIsNone(el.resolve_range(el.RANGE_ALL, 10.0))
        self.assertEqual(el.resolve_range(el.RANGE_INOUT, 10.0, marked=(2.0, 4.0)), (2.0, 4.0))
        with self.assertRaises(ValueError):
            el.resolve_range(el.RANGE_INOUT, 10.0, marked=None)
        self.assertEqual(el.resolve_range(el.RANGE_CUSTOM, 10.0, custom=("0:02", "0:05")), (2.0, 5.0))
        self.assertEqual(el.resolve_range(el.RANGE_CUSTOM, 10.0, custom=("2", "99")), (2.0, 10.0))   # el fin se recorta
        for bad in (("5", "2"), ("x", "3"), ("3", "3"), ("20", "30")):
            with self.assertRaises(ValueError, msg=bad):
                el.resolve_range(el.RANGE_CUSTOM, 10.0, custom=bad)


if __name__ == "__main__":
    unittest.main()


class LastLook(unittest.TestCase):
    def test_initial_enhance_merges_prefs_and_last_look(self):
        with tempfile.TemporaryDirectory() as d:
            s = Settings(os.path.join(d, "s.json"))
            el.store_global_prefs(s, EnhanceSettings(engine="classic", power="Eco").normalized())
            el.store_last_look(s, EnhanceSettings(target="2K", sharp=44, grain=9, enabled=True).normalized())
            es = el.initial_enhance(s)
            self.assertEqual((es.engine, es.power), ("classic", "Eco"))
            self.assertEqual((es.target, es.sharp, es.grain), ("2K", 44, 9))
            self.assertFalse(es.enabled)

    def test_classic_environment_does_not_load_ai(self):
        import sys as _s
        was = {m: m in _s.modules for m in ("torch", "onnxruntime")}
        env = models.environment(check_ai=False)
        self.assertTrue(env["classic_ok"])
        self.assertEqual({m: m in _s.modules for m in was}, was)
