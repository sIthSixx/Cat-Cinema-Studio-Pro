"""Lógica de los paneles de efectos y de Cat Color: deslizadores, curvas, gotero y edición con deshacer."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import fx_logic as fl  # noqa: E402
from editor.controller import Controller  # noqa: E402
from pyedit import catcolor, effects  # noqa: E402
from pyedit.project import TClip  # noqa: E402


class Sliders(unittest.TestCase):
    def test_roundtrip_every_param(self):
        for d in effects.REGISTRY.values():
            for p in d.params:
                if p.kind not in ("float", "int"):
                    continue
                for v in (p.lo, p.default, p.hi):
                    back = fl.from_slider(p, fl.to_slider(p, v))
                    self.assertAlmostEqual(back, v, delta=max(p.step, (p.hi - p.lo) / fl.slider_max(p)) + 1e-9, msg=f"{d.type}.{p.key}")

    def test_clamped_and_decimals(self):
        p = effects.get("gaussian_blur").param("radius")
        self.assertEqual(fl.to_slider(p, -5), 0)
        self.assertEqual(fl.to_slider(p, 999), fl.SLIDER_STEPS)
        self.assertEqual(fl.decimals(p), 1)
        self.assertEqual(fl.decimals(effects.get("posterize").param("levels")), 0)
        self.assertEqual(fl.decimals(effects.get("brightness_contrast").param("brightness")), 2)


class Curves(unittest.TestCase):
    def test_add_move_remove(self):
        pts = [[0.0, 0.0], [1.0, 1.0]]
        pts, i = fl.curve_add(pts, 0.5, 0.7)
        self.assertEqual((i, pts[1]), (1, [0.5, 0.7]))
        pts, i = fl.curve_add(pts, 0.505, 0.2)                    # demasiado cerca de otro punto
        self.assertIsNone(i)
        pts = fl.curve_move(pts, 1, 5.0, 2.0)                     # no se pasa del vecino ni del rango
        self.assertEqual(pts[1], [0.99, 1.0])
        pts = fl.curve_move(pts, 0, 0.4, 0.3)                     # los extremos solo suben y bajan
        self.assertEqual(pts[0], [0.0, 0.3])
        self.assertEqual(fl.curve_remove(pts, 0), pts)
        self.assertEqual(len(fl.curve_remove(pts, 1)), 2)

    def test_hit_and_limit_and_value(self):
        pts = [[0.0, 0.0], [0.5, 0.8], [1.0, 1.0]]
        self.assertEqual(fl.curve_hit(pts, 0.51, 0.79), 1)
        self.assertIsNone(fl.curve_hit(pts, 0.2, 0.9))
        self.assertAlmostEqual(fl.curve_value(pts, 0.25), 0.4)
        big = [[i / 11, i / 11] for i in range(12)]
        self.assertIsNone(fl.curve_add(big, 0.013, 0.1)[1])       # tope de puntos

    def test_curve_param_accepts_edited_curve(self):
        e = effects.new_entry("cat_color")
        pts, _ = fl.curve_add([[0, 0], [1, 1]], 0.4, 0.6)
        effects.set_param(e, "curve_master", pts)
        self.assertEqual(effects.resolved(e)["curve_master"], pts)


class Eyedropper(unittest.TestCase):
    def test_sample_and_bounds(self):
        img = [[(0, 255, 0)] * 6 for _ in range(6)]
        img[3][3] = (255, 255, 255)
        self.assertEqual(fl.sample_color(img, 0, 0), "#00ff00")
        self.assertIsNone(fl.sample_color(img, 9, 1))
        self.assertIsNone(fl.sample_color(img, -1, 1))
        mid = fl.sample_color(img, 3, 3, radius=1)               # promedia el bloque: casi verde con un píxel blanco
        self.assertTrue(mid.startswith("#1c"))

    def test_names_and_suggestions(self):
        self.assertEqual(fl.hue_name("#00ff00"), "Verde")
        self.assertEqual(fl.hue_name("#0000ff"), "Azul")
        self.assertEqual(fl.hue_name("#ffffff"), "Blanco")
        self.assertEqual(fl.hue_name("#101010"), "Negro")
        self.assertEqual(fl.suggest_key("#00ff00")["mode"], "chroma")
        self.assertEqual(fl.suggest_key("#c8a080")["mode"], "chroma")       # cualquier color con tono va por croma
        self.assertEqual(fl.suggest_key("#c2c1c1")["mode"], "color")        # blanco / gris / negro: color exacto
        self.assertGreater(fl.suggest_key("#00ff00")["despill"], 0)
        self.assertEqual(fl.suggest_key("#c81e23")["despill"], 0)
        self.assertLess(fl.suggest_key("#20942f")["similarity"], fl.key_chroma_distance("#20942f") * 0.6)

    def test_the_eyedropper_key_works_with_any_color(self):
        """Fondo de un color con luz desigual + sujeto (camiseta gris oscura y cara): se quita el fondo y se queda el
        sujeto, sea el fondo verde, azul, rojo, amarillo, naranja, magenta, cian o violeta."""
        import random
        import shutil
        import subprocess
        from pyedit import effects
        if not shutil.which("ffmpeg"):
            self.skipTest("sin ffmpeg")
        w, h = 96, 54
        rnd = random.Random(3)

        def inside(x, y):
            return ((x - 48) / 18) ** 2 + ((y - 33) / 21) ** 2 < 1
        for rgb in ((40, 180, 60), (30, 70, 200), (200, 30, 35), (230, 200, 30), (235, 120, 20), (200, 40, 170),
                    (30, 190, 200), (110, 50, 190)):
            buf = bytearray()
            for y in range(h):
                for x in range(w):
                    if inside(x, y):
                        px = (205, 150, 120) if (x - 48) ** 2 + (y - 21) ** 2 < 64 else (60, 60, 70)
                    else:
                        k = 0.8 + 0.35 * x / w
                        px = tuple(c * k for c in rgb)
                    buf += bytes(max(0, min(255, int(c + rnd.gauss(0, 5)))) for c in px)
            pick = "#%02x%02x%02x" % tuple(buf[(27 * w + 10) * 3 + i] for i in range(3))
            p = {d.key: d.default for d in effects.get("chroma_key").params}
            p.update(fl.suggest_key(pick))
            chain = ",".join(i for i in effects._chroma_key(p, type("C", (), {"scale": 1.0})()) if isinstance(i, str))
            out = subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                                  "-i", "pipe:0", "-vf", "format=yuv444p," + chain + ",format=rgba", "-f", "rawvideo",
                                  "-pix_fmt", "rgba", "pipe:1"], input=bytes(buf), capture_output=True, check=True).stdout
            bg = [out[(y * w + x) * 4 + 3] for y in range(h) for x in range(w) if not inside(x, y)]
            fg = [out[(y * w + x) * 4 + 3] for y in range(h) for x in range(w) if inside(x, y)]
            self.assertLess(sum(bg) / len(bg), 255 * 0.05, f"{rgb}: el fondo no se quitó")
            self.assertGreater(sum(fg) / len(fg), 255 * 0.9, f"{rgb}: se comió al sujeto")


class Editor(unittest.TestCase):
    def setUp(self):
        self.c = Controller()
        self.c.project.clips += [TClip("v", "video", 0, 0.0, "x.mp4", 0, 10, 10),
                                 TClip("w", "video", 0, 10.0, "x.mp4", 0, 10, 10)]
        self.e = fl.FxEditor(self.c)

    def test_add_set_remove_undo_steps(self):
        fid = self.e.add("v", "gaussian_blur", {"radius": 30})
        self.assertEqual(effects.resolved(self.c.project.clip("v").effects[0])["radius"], 30)
        self.e.set("v", fid, "radius", 12)
        self.assertEqual(effects.resolved(self.c.project.clip("v").effects[0])["radius"], 12)
        self.e.remove("v", fid)
        self.assertEqual(self.c.project.clip("v").effects, [])
        for _ in range(3):
            self.c.undo()
        self.assertEqual(self.c.project.clip("v").effects, [])
        self.assertFalse(self.c.can_undo)

    def test_live_drag_is_one_undo_step(self):
        fid = self.e.add("v", "gaussian_blur")
        before = len(self.c._undo)
        tok = self.e.begin()
        for v in (5, 10, 20, 40):
            self.e.live(tok, "v", fid, "radius", v)
        self.assertTrue(self.e.end(tok))
        self.assertEqual(len(self.c._undo), before + 1)
        self.assertEqual(effects.resolved(self.c.project.clip("v").effects[0])["radius"], 40)
        self.c.undo()
        self.assertEqual(effects.resolved(self.c.project.clip("v").effects[0])["radius"], 8.0)

    def test_live_drag_creates_cat_color_on_demand(self):
        tok = self.e.begin()
        self.e.live(tok, "v", "", "temperature", 30, type_="cat_color")
        self.e.live(tok, "v", "", "temperature", 55, type_="cat_color")
        self.e.end(tok)
        entries = self.c.project.clip("v").effects
        self.assertEqual([x["type"] for x in entries], ["cat_color"])
        self.assertEqual(effects.resolved(entries[0])["temperature"], 55)

    def test_chroma_key_is_per_clip_and_replaceable(self):
        kid = self.e.add_chroma_key("v", "#00ff00")
        self.assertEqual(self.e.add_chroma_key("v", "#00ff00"), kid)       # mismo color: no se duplica
        self.e.add_chroma_key("v", "#0000ff")
        self.assertEqual(len(fl.chroma_keys(self.c.project.clip("v"))), 2)
        self.assertEqual(fl.chroma_keys(self.c.project.clip("w")), [])      # el otro clip no se toca
        self.e.remove("v", kid)
        self.assertEqual(len(fl.chroma_keys(self.c.project.clip("v"))), 1)
        with self.assertRaises(ValueError):
            audio = TClip("a", "audio", 3, 0.0, "x", 0, 2, 2)
            self.c.project.clips.append(audio)
            self.e.add_chroma_key("a", "#00ff00")

    def test_key_survives_cut_and_fragments_diverge(self):
        self.e.add_chroma_key("v", "#00ff00")
        right = self.c.project.split(5.0, ids=["v"])[0]
        self.assertEqual(len(fl.chroma_keys(self.c.project.clip(right))), 1)
        self.e.remove(right, fl.chroma_keys(self.c.project.clip(right))[0]["id"])
        self.assertEqual(len(fl.chroma_keys(self.c.project.clip("v"))), 1)
        self.assertEqual(fl.chroma_keys(self.c.project.clip(right)), [])

    def test_look_and_section_reset(self):
        self.e.look("v", "Noir de alto contraste")
        entry = fl.cat_color_entry(self.c.project.clip("v"))
        self.assertFalse(fl.section_is_default(entry, "Básico"))
        self.assertFalse(fl.section_is_default(entry, "Viñeta"))
        self.assertTrue(fl.section_is_default(entry, "Curvas"))
        with self.c.transaction("Restablecer"):
            fl.reset_section("v", "Viñeta")(self.c.project)
        entry = fl.cat_color_entry(self.c.project.clip("v"))
        self.assertTrue(fl.section_is_default(entry, "Viñeta"))
        self.assertNotIn("look", entry)

    def test_apply_preset_appends_or_replaces(self):
        fid = self.e.add("v", "sharpen")
        preset = effects.clone_entries(self.c.project.clip("v").effects)
        self.e.apply_preset("w", preset)
        self.e.apply_preset("w", preset)
        self.assertEqual(len(self.c.project.clip("w").effects), 2)
        self.e.apply_preset("w", preset, replace=True)
        self.assertEqual(len(self.c.project.clip("w").effects), 1)
        audio = TClip("a", "audio", 3, 0.0, "x", 0, 2, 2)
        self.c.project.clips.append(audio)
        self.e.apply_preset("a", preset)                                    # un efecto de video no entra en un clip de audio
        self.assertEqual(audio.effects, [])

    def test_signature_changes_only_with_structure(self):
        a = fl.effect_signature(self.c.project.clip("v"))
        fid = self.e.add("v", "sharpen")
        b = fl.effect_signature(self.c.project.clip("v"))
        self.e.set("v", fid, "amount", 3)
        self.assertEqual(b, fl.effect_signature(self.c.project.clip("v")))
        self.assertNotEqual(a, b)
        self.e.toggle("v", fid, False)
        self.assertNotEqual(b, fl.effect_signature(self.c.project.clip("v")))


if __name__ == "__main__":
    unittest.main()


class FrameFractionTest(unittest.TestCase):
    def test_frame_fraction(self):
        from editor import fx_logic as fl
        rect = (100, 50, 400, 200)
        self.assertEqual(fl.frame_fraction(300, 150, rect), (0.5, 0.5))
        self.assertEqual(fl.frame_fraction(100, 50, rect), (0.0, 0.0))
        self.assertIsNone(fl.frame_fraction(99, 150, rect))      # banda negra
        self.assertIsNone(fl.frame_fraction(500, 150, rect))
        self.assertIsNone(fl.frame_fraction(300, 150, (0, 0, 0, 10)))


class ApplyFromPanelTest(unittest.TestCase):
    def setUp(self):
        from editor.controller import Controller
        from editor import presets as pr
        import tempfile
        self.c = Controller()
        p = self.c.project
        p.clips += [TClip(id="v", kind="video", track=0, start=0, path="a.mp4", src_in=0, src_out=2, src_len=2, link="L"),
                    TClip(id="a", kind="audio", track=3, start=0, path="a.mp4", src_in=0, src_out=2, src_len=2, link="L")]
        self.presets = pr.PresetStore(tempfile.mkdtemp())

    def test_effect_look_preset_and_audio_to_linked(self):
        from editor import fx_logic as fl
        from pyedit import effects
        msg = fl.apply_from_panel(self.c, self.presets, "effect", "gaussian_blur", ["v"])
        self.assertIn("aplicado", msg)
        self.assertEqual([e["type"] for e in self.c.project.clip("v").effects], ["gaussian_blur"])
        fl.apply_from_panel(self.c, self.presets, "effect", "audio_compressor", ["v"])           # audio sobre un video → su audio enlazado
        self.assertEqual([e["type"] for e in self.c.project.clip("a").effects], ["audio_compressor"])
        fl.apply_from_panel(self.c, self.presets, "look", "Sepia", ["v"])
        self.assertTrue(fl.cat_color_entry(self.c.project.clip("v")))
        again = fl.apply_from_panel(self.c, self.presets, "effect", "cat_color", ["v"])
        self.assertIn("ya estaba", again)
        self.presets.add_from_clip("mio", self.c.project.clip("v"))
        self.c.project.clip("v").effects.clear()
        fl.apply_from_panel(self.c, self.presets, "preset", "mio", ["v"])
        self.assertEqual({e["type"] for e in self.c.project.clip("v").effects}, {"gaussian_blur", "cat_color"})
        self.c.undo()
        self.assertEqual(self.c.project.clip("v").effects, [])
        self.assertIn("Selecciona", fl.apply_from_panel(self.c, self.presets, "effect", "invert", []))
        self.assertIn("audio", fl.apply_from_panel(self.c, self.presets, "effect", "audio_compressor", ["nope"]) + "audio")


class TransitionApplyTest(unittest.TestCase):
    def test_apply_transition_sides_and_undo(self):
        from editor import presets as pr
        import tempfile
        c = Controller()
        c.project.clips += [TClip(id="a", kind="video", track=0, start=0, path="a.mp4", src_in=0, src_out=2, src_len=3),
                            TClip(id="b", kind="video", track=0, start=2, path="b.mp4", src_in=0, src_out=2, src_len=3),
                            TClip(id="t", kind="text", track=1, start=0, src_out=1)]
        store = pr.PresetStore(tempfile.mkdtemp())
        msg = fl.apply_from_panel(c, store, "transition", "dissolve", ["b"], "in")
        self.assertIn("Disolvencia", msg)
        self.assertEqual(c.project.clip("b").trans_in["type"], "dissolve")
        fl.apply_from_panel(c, store, "transition", "wipe_lr", ["a"], "out")             # pegado → entrada de b
        self.assertEqual(c.project.clip("b").trans_in["type"], "wipe_lr")
        self.assertIn("video", fl.apply_from_panel(c, store, "transition", "dissolve", ["t"], "in"))
        c.undo()
        self.assertEqual(c.project.clip("b").trans_in["type"], "dissolve")
