"""Motor de efectos (pyedit.effects + pyedit.catcolor): registro, edición por clip y render real con FFmpeg."""
import copy
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402

from pyedit import Project, catcolor, effects, motion, render_project  # noqa: E402
from pyedit.project import TClip  # noqa: E402

FAST_V = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p"]
W, H = 320, 180


def run(cmd):
    subprocess.run(cmd, check=True, capture_output=True)


def make_color(path, color, w=160, h=90, seconds=1.0, box=None, freq=None):
    vf = f"drawbox=x={box[0]}:y={box[1]}:w={box[2]}:h={box[3]}:color=white:t=fill" if box else "null"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={color}:s={w}x{h}:r=25",
           "-f", "lavfi", "-i", f"sine=frequency={freq or 440}", "-t", str(seconds), "-vf", vf, *FAST_V,
           "-c:a", "aac", path]
    run(cmd)


def rgb_frame(video, t=0.2):
    from pyedit import probe
    info = probe(video)
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(info.height, info.width, 3).astype(int)


def audio_rms(path):
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-f", "f32le", "-ac", "1", "-ar", "48000", "-"],
                       capture_output=True, check=True)
    a = np.frombuffer(r.stdout, np.float32)
    return float(np.sqrt(np.mean(a ** 2))) if len(a) else 0.0


class Registry(unittest.TestCase):
    def test_every_effect_is_well_formed(self):
        self.assertGreaterEqual(len(effects.defs_for("video")), 20)
        self.assertGreaterEqual(len(effects.defs_for("audio")), 15)
        for d in effects.REGISTRY.values():
            keys = [p.key for p in d.params]
            self.assertEqual(len(keys), len(set(keys)), d.type)
            for p in d.params:                                   # el valor por defecto es válido
                effects.clamp_value(p, p.default)
            entry = effects.new_entry(d.type)
            items = d.build(effects.resolved(entry), effects.Ctx())
            self.assertIsInstance(items, list, d.type)

    def test_filters_exist_in_this_ffmpeg(self):
        have = effects.available_filters()
        if have is None:
            self.skipTest("no se pudo consultar ffmpeg")
        for d in effects.REGISTRY.values():
            self.assertEqual(effects.missing_filters(d), [], d.type)

    def test_param_clamp_and_validation(self):
        e = effects.new_entry("gaussian_blur")
        self.assertEqual(effects.set_param(e, "radius", 9999), 100.0)
        e = effects.new_entry("chroma_key")
        self.assertEqual(effects.set_param(e, "color", "12AB9f"), "#12ab9f")
        with self.assertRaises(ValueError):
            effects.set_param(e, "color", "verde")
        with self.assertRaises(ValueError):
            effects.set_param(e, "mode", "otro")
        with self.assertRaises(KeyError):
            effects.set_param(e, "no_existe", 1)
        e = effects.new_entry("cat_color")
        self.assertEqual(effects.set_param(e, "wheel_mid", [370, 5]), [10.0, 1.0])
        self.assertEqual(effects.set_param(e, "curve_master", [[1, 1], [0, 0], [0.5, 0.7]]), [[0, 0], [0.5, 0.7], [1, 1]])

    def test_categories_have_all_effects(self):
        for media in ("video", "audio"):
            listed = [d.type for _, ds in effects.categories(media) for d in ds]
            self.assertEqual(sorted(listed), sorted(d.type for d in effects.defs_for(media)))

    def test_identity_effects_add_no_filters(self):
        for t in ("brightness_contrast", "hue_saturation", "color_balance", "cat_color", "exposure", "audio_eq3",
                  "audio_pitch", "audio_pan"):
            d = effects.get(t)
            self.assertEqual(d.build(effects.defaults(d), effects.Ctx()), [], t)


class WheelMath(unittest.TestCase):
    def test_wheel_roundtrip_and_neutral_luma(self):
        for h in (0, 90, 200, 330):
            r, g, b = catcolor.wheel_rgb([h, 0.8])
            self.assertAlmostEqual(r + g + b, 0.0, places=6)
            x, y = catcolor.wheel_to_xy([h, 0.8])
            h2, a2 = catcolor.wheel_from_xy(x, y)
            self.assertAlmostEqual(a2, 0.8, places=6)
            self.assertAlmostEqual(((h2 - h + 180) % 360) - 180, 0.0, places=4)
        self.assertEqual(catcolor.wheel_rgb([120, 0]), (0.0, 0.0, 0.0))

    def test_tone_curve_is_increasing(self):
        p = effects.defaults(effects.get("cat_color"))
        p.update(shadows=100, lum_shadows=100, highlights=-100, lum_high=-100, lum_mid=-100)
        xs = [pt[1] for pt in catcolor.tone_points(p)]
        self.assertEqual(xs, sorted(xs))

    def test_looks_are_valid(self):
        self.assertGreaterEqual(len(catcolor.LOOK_NAMES), 15)
        for name in catcolor.LOOK_NAMES:
            e = effects.new_entry("cat_color")
            catcolor.apply_look(e, name)
            p = effects.resolved(e)
            self.assertTrue(catcolor.grade_items(p, effects.Ctx()), name)
            self.assertEqual(e["look"], name)


class ProjectOps(unittest.TestCase):
    def setUp(self):
        self.p = Project(width=W, height=H)
        self.c = TClip(id="a", kind="video", track=0, start=0.0, path="x.mp4", src_in=0, src_out=10, src_len=10)
        self.a = TClip(id="b", kind="audio", track=3, start=0.0, path="x.mp4", src_in=0, src_out=10, src_len=10)
        self.p.clips += [self.c, self.a]

    def test_add_set_move_toggle_remove(self):
        a = self.p.fx_edit("a", "add", type="gaussian_blur")
        b = self.p.fx_edit("a", "add", type="sharpen")
        self.assertEqual([e["type"] for e in self.c.effects], ["gaussian_blur", "sharpen"])
        self.p.fx_edit("a", "move", fx_id=b, index=0)
        self.assertEqual([e["type"] for e in self.c.effects], ["sharpen", "gaussian_blur"])
        self.p.fx_edit("a", "set", fx_id=a, key="radius", value=20)
        self.assertEqual(effects.resolved(self.c.effects[1])["radius"], 20)
        self.p.fx_edit("a", "toggle", fx_id=a, value=False)
        self.assertFalse(self.c.effects[1]["on"])
        self.p.fx_edit("a", "reset", fx_id=a)
        self.assertEqual(effects.resolved(self.c.effects[1])["radius"], 8.0)
        self.p.fx_edit("a", "remove", fx_id=b)
        self.assertEqual(len(self.c.effects), 1)

    def test_unique_and_media_rules(self):
        i1 = self.p.fx_edit("a", "add", type="cat_color")
        i2 = self.p.fx_edit("a", "add", type="cat_color")
        self.assertEqual(i1, i2)
        self.assertEqual(len(self.c.effects), 1)
        with self.assertRaises(ValueError):
            self.p.fx_edit("a", "add", type="audio_eq3")        # efecto de audio en un clip de video
        with self.assertRaises(ValueError):
            self.p.fx_edit("b", "add", type="gaussian_blur")
        text = TClip(id="t", kind="text", track=1, start=0, src_out=3, text="hola")
        self.p.clips.append(text)
        with self.assertRaises(ValueError):
            self.p.fx_edit("t", "add", type="gaussian_blur")

    def test_look_creates_color_effect(self):
        self.p.fx_edit("a", "look", value="Sepia")
        e = self.c.effects[0]
        self.assertEqual(e["type"], "cat_color")
        self.assertEqual(e["look"], "Sepia")
        self.p.fx_edit("a", "set", fx_id=e["id"], key="exposure", value=0.5)
        self.assertNotIn("look", e)                              # al retocar deja de ser «el look»

    def test_split_fragments_are_independent(self):
        self.p.fx_edit("a", "add", type="gaussian_blur")
        self.p.fx_edit("a", "add", type="chroma_key")
        right_id = self.p.split(4.0, ids=["a"])[0]
        right = self.p.clip(right_id)
        self.assertEqual([e["type"] for e in right.effects], ["gaussian_blur", "chroma_key"])
        self.assertNotEqual({e["id"] for e in right.effects}, {e["id"] for e in self.c.effects})
        self.p.fx_edit(right_id, "remove", fx_id=right.effects[1]["id"])
        self.p.fx_edit("a", "set", fx_id=self.c.effects[0]["id"], key="radius", value=50)
        self.assertEqual(len(self.c.effects), 2)
        self.assertEqual(effects.resolved(right.effects[0])["radius"], 8.0)

    def test_roundtrip_json_and_paste(self):
        self.p.fx_edit("a", "add", type="chroma_key")
        self.p.fx_edit("a", "look", value="Neón cyber")
        again = Project.from_dict(copy.deepcopy(self.p.to_dict()))
        self.assertEqual(again.clip("a").effects, self.c.effects)
        other = TClip(id="o", kind="video", track=1, start=20, path="y.mp4", src_in=0, src_out=2, src_len=2)
        self.p.clips.append(other)
        self.p.fx_edit("o", "replace", value=self.c.effects)
        self.assertEqual([e["type"] for e in other.effects], ["chroma_key", "cat_color"])


class Rendered(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = cls._tmp.name
        cls.red = os.path.join(cls.dir, "red.mp4")
        cls.green = os.path.join(cls.dir, "green.mp4")
        cls.gray = os.path.join(cls.dir, "gray.mp4")
        make_color(cls.red, "red")
        make_color(cls.green, "0x00ff00", box=(60, 30, 40, 30))        # pantalla verde con un cuadro blanco al centro
        make_color(cls.gray, "0x808080")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def clip(self, path, track=0, **kw):
        base = dict(id=f"c{track}{len(kw)}", kind="video", track=track, start=0.0, path=path, src_in=0.0, src_out=1.0, src_len=1.0)
        base.update(kw)
        return TClip(**base)

    def render(self, build, name):
        p = Project(width=W, height=H)
        build(p)
        out = os.path.join(self.dir, name + ".mp4")
        render_project(p, out, video_args=FAST_V)
        return out

    def with_fx(self, path, *fx, track=0, name="fx"):
        def build(p):
            c = self.clip(path, track)
            p.clips.append(c)
            for t, params in fx:
                eid = p.fx_edit(c.id, "add", type=t)
                for k, v in params.items():
                    p.fx_edit(c.id, "set", fx_id=eid, key=k, value=v)
        return self.render(build, name)

    def center(self, video, t=0.2):
        f = rgb_frame(video, t)
        return f[H // 2, W // 2], f[5, 5]

    def test_every_video_effect_renders(self):
        failures = []
        for d in effects.defs_for("video"):
            try:
                out = self.with_fx(self.gray, (d.type, {}), name=f"all_{d.type}")
                self.assertTrue(os.path.getsize(out) > 0)
            except Exception as exc:                                # noqa: BLE001
                failures.append(f"{d.type}: {str(exc)[-300:]}")
        self.assertEqual(failures, [])

    def test_every_audio_effect_renders(self):
        failures = []
        for d in effects.defs_for("audio"):
            def build(p, d=d):
                p.clips.append(self.clip(self.gray, 0, id="v"))
                a = TClip(id="au", kind="audio", track=3, start=0.0, path=self.gray, src_in=0, src_out=1.0, src_len=1.0)
                p.clips.append(a)
                p.fx_edit("au", "add", type=d.type)
            try:
                out = self.render(build, f"aud_{d.type}")
                self.assertTrue(os.path.getsize(out) > 0)
            except Exception as exc:                                # noqa: BLE001
                failures.append(f"{d.type}: {str(exc)[-300:]}")
        self.assertEqual(failures, [])

    def test_brightness_changes_pixels(self):
        base, _ = self.center(self.with_fx(self.gray, name="b0"))
        bright, _ = self.center(self.with_fx(self.gray, ("brightness_contrast", {"brightness": 0.3}), name="b1"))
        dark, _ = self.center(self.with_fx(self.gray, ("brightness_contrast", {"brightness": -0.3}), name="b2"))
        self.assertGreater(bright[0], base[0] + 25)
        self.assertLess(dark[0], base[0] - 25)

    def test_effect_order_matters_and_toggle_is_noop(self):
        inv, _ = self.center(self.with_fx(self.red, ("invert", {}), name="inv"))
        self.assertLess(inv[0], 40)
        self.assertGreater(inv[1], 200)                                # rojo invertido = cian

        def build(p):
            c = self.clip(self.red)
            p.clips.append(c)
            eid = p.fx_edit(c.id, "add", type="invert")
            p.fx_edit(c.id, "toggle", fx_id=eid, value=False)
        off, _ = self.center(self.render(build, "inv_off"))
        self.assertGreater(off[0], 200)

    def test_cat_color_temperature_and_black_white(self):
        warm, _ = self.center(self.with_fx(self.gray, ("cat_color", {"temperature": 80}), name="warm"))
        cold, _ = self.center(self.with_fx(self.gray, ("cat_color", {"temperature": -80}), name="cold"))
        self.assertGreater(warm[0], warm[2] + 20)
        self.assertGreater(cold[2], cold[0] + 20)
        bw, _ = self.center(self.with_fx(self.red, ("cat_color", {"saturation": -100}), name="bw"))
        self.assertLess(abs(bw[0] - bw[1]), 12)

    def test_cat_color_look_and_mix(self):
        def build(mix):
            def f(p):
                c = self.clip(self.gray)
                p.clips.append(c)
                p.fx_edit(c.id, "look", value="Cálido atardecer")
                e = c.effects[0]
                p.fx_edit(c.id, "set", fx_id=e["id"], key="mix", value=mix)
            return f
        full, _ = self.center(self.render(build(100), "look_full"))
        none, _ = self.center(self.render(build(0), "look_none"))
        half, _ = self.center(self.render(build(50), "look_half"))
        self.assertGreater(full[0] - full[2], 25)                       # cálido
        self.assertLess(abs(none[0] - none[2]), 6)                      # mezcla 0 = original
        self.assertTrue(abs(none[0] - none[2]) < abs(half[0] - half[2]) < abs(full[0] - full[2]))

    def test_cat_color_curves_and_wheels_and_hsl(self):
        lifted, _ = self.center(self.with_fx(self.gray, ("cat_color", {"curve_master": [[0, 0], [0.5, 0.8], [1, 1]]}), name="cv"))
        self.assertGreater(lifted[0], 160)
        wheel, _ = self.center(self.with_fx(self.gray, ("cat_color", {"wheel_mid": [0, 1.0]}), name="wh"))
        self.assertGreater(wheel[0], wheel[1] + 15)                     # rueda hacia el rojo
        hsl, _ = self.center(self.with_fx(self.red, ("cat_color", {"hsl_red_sat": -100}), name="hsl"))
        self.assertLess(hsl[0] - hsl[1], 80)                            # los rojos pierden saturación

    def test_chroma_key_reveals_lower_track(self):
        def build(p):
            p.clips.append(self.clip(self.red, 0, id="bg"))
            g = self.clip(self.green, 1, id="fg")
            p.clips.append(g)
            eid = p.fx_edit("fg", "add", type="chroma_key")
            p.fx_edit("fg", "set", fx_id=eid, key="color", value="#00ff00")
        out = self.render(build, "key")
        f = rgb_frame(out)
        self.assertGreater(f[5, 5][0], 200)                             # el verde desapareció: se ve el rojo de abajo
        self.assertLess(f[5, 5][1], 60)
        self.assertGreater(f[H // 2, W // 2][1], 200)                   # el cuadro blanco se queda
        self.assertGreater(f[H // 2, W // 2][2], 200)

    def test_chroma_key_without_effect_keeps_green(self):
        def build(p):
            p.clips.append(self.clip(self.red, 0, id="bg"))
            p.clips.append(self.clip(self.green, 1, id="fg"))
        f = rgb_frame(self.render(build, "nokey"))
        self.assertGreater(f[5, 5][1], 200)

    def test_two_chroma_keys_and_independent_fragments(self):
        def build(p):
            p.clips.append(self.clip(self.red, 0, id="bg", src_out=1.0))
            g = self.clip(self.green, 1, id="fg")
            p.clips.append(g)
            eid = p.fx_edit("fg", "add", type="chroma_key")
            p.fx_edit("fg", "set", fx_id=eid, key="color", value="#00ff00")
            right = p.split(0.5, ids=["fg"])[0]                         # la parte derecha conserva el croma…
            r = p.clip(right)
            p.fx_edit(right, "remove", fx_id=r.effects[0]["id"])        # …y aquí se lo quito: solo a este fragmento
        out = self.render(build, "frag")
        early = rgb_frame(out, 0.2)
        late = rgb_frame(out, 0.8)
        self.assertGreater(early[5, 5][0], 200)                        # primera mitad: verde quitado → rojo
        self.assertGreater(late[5, 5][1], 200)                         # segunda mitad: sin croma → verde

    def test_crop_reveals_lower_track(self):
        def build(p):
            p.clips.append(self.clip(self.red, 0, id="bg"))
            p.clips.append(self.clip(self.gray, 1, id="fg"))
            eid = p.fx_edit("fg", "add", type="crop")
            p.fx_edit("fg", "set", fx_id=eid, key="left", value=50)
        f = rgb_frame(self.render(build, "crop"))
        self.assertGreater(f[H // 2, 20][0], 200)                      # izquierda recortada: rojo de abajo
        self.assertLess(abs(f[H // 2, W - 20][0] - 128), 12)           # derecha: el gris

    def test_effect_with_transform_and_animated_opacity(self):
        def build(p):
            p.clips.append(self.clip(self.red, 0, id="bg"))
            c = self.clip(self.gray, 1, id="fg")
            p.clips.append(c)
            p.fx_edit("fg", "add", type="gaussian_blur")
            motion.set_value(c, "scale", 50, 0)
            motion.toggle_animation(c, "opacity", True, 0.0)
            motion.set_value(c, "opacity", 1.0, 1.0)
            motion.set_value(c, "opacity", 0.0, 0.0)
        out = self.render(build, "mix")
        mid = rgb_frame(out, 0.5)[H // 2, W // 2]
        self.assertTrue(mid[0] > mid[1])                               # mezcla de gris y rojo
        self.assertGreater(rgb_frame(out, 0.5)[5, 5][0], 200)          # fuera del cuadro escalado: rojo

    def test_alpha_survives_unsafe_effect_after_key(self):
        def build(p):
            p.clips.append(self.clip(self.red, 0, id="bg"))
            p.clips.append(self.clip(self.green, 1, id="fg"))
            e = p.fx_edit("fg", "add", type="chroma_key")
            p.fx_edit("fg", "set", fx_id=e, key="color", value="#00ff00")
            p.fx_edit("fg", "add", type="denoise")                     # este filtro pierde el alfa si no se protege
        f = rgb_frame(self.render(build, "keydn"))
        self.assertGreater(f[5, 5][0], 200)

    def test_audio_highpass_removes_low_tone(self):
        def build(on):
            def f(p):
                p.clips.append(self.clip(self.gray, 0, id="v"))
                a = TClip(id="au", kind="audio", track=3, start=0.0, path=self.gray, src_in=0, src_out=1.0, src_len=1.0)
                p.clips.append(a)
                if on:
                    e = p.fx_edit("au", "add", type="audio_highpass")
                    p.fx_edit("au", "set", fx_id=e, key="freq", value=3000)
            return f
        make_color(os.path.join(self.dir, "low.mp4"), "gray", freq=200)
        low = os.path.join(self.dir, "low.mp4")

        def build_low(on):
            def f(p):
                p.clips.append(self.clip(low, 0, id="v"))
                a = TClip(id="au", kind="audio", track=3, start=0.0, path=low, src_in=0, src_out=1.0, src_len=1.0)
                p.clips.append(a)
                if on:
                    e = p.fx_edit("au", "add", type="audio_highpass")
                    p.fx_edit("au", "set", fx_id=e, key="freq", value=3000)
            return f
        plain = audio_rms(self.render(build_low(False), "au_plain"))
        filt = audio_rms(self.render(build_low(True), "au_hp"))
        self.assertGreater(plain, 0.05)
        self.assertLess(filt, plain * 0.2)

    def test_audio_effects_are_per_fragment(self):
        low = os.path.join(self.dir, "low2.mp4")
        make_color(low, "gray", freq=200, seconds=2.0)

        def build(p):
            p.clips.append(self.clip(low, 0, id="v", src_out=2.0, src_len=2.0))
            a = TClip(id="au", kind="audio", track=3, start=0.0, path=low, src_in=0, src_out=2.0, src_len=2.0)
            p.clips.append(a)
            e = p.fx_edit("au", "add", type="audio_highpass")
            p.fx_edit("au", "set", fx_id=e, key="freq", value=3000)
            right = p.split(1.0, ids=["au"])[0]
            p.fx_edit(right, "remove", fx_id=p.clip(right).effects[0]["id"])
        out = self.render(build, "au_frag")
        first = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", "0.2", "-t", "0.6", "-i", out, "-f", "f32le", "-ac", "1", "-"],
                               capture_output=True, check=True).stdout
        second = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", "1.2", "-t", "0.6", "-i", out, "-f", "f32le", "-ac", "1", "-"],
                                capture_output=True, check=True).stdout
        rms = lambda b: float(np.sqrt(np.mean(np.frombuffer(b, np.float32) ** 2)))     # noqa: E731
        self.assertLess(rms(first), 0.03)
        self.assertGreater(rms(second), 0.05)


if __name__ == "__main__":
    unittest.main()


class PreviewHelpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = cls._tmp.name
        cls.src = os.path.join(cls.dir, "g.mp4")
        make_color(cls.src, "0x808080", seconds=1.0)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_extract_and_look_thumbnails(self):
        from pyedit import preview
        png = os.path.join(self.dir, "f.png")
        self.assertTrue(preview.extract_frame(self.src, 0.2, png, 160))
        names = ["Cálido atardecer", "Frío ártico", "Blanco y negro clásico"]
        got = preview.look_thumbnails(png, names, os.path.join(self.dir, "th"), width=64)
        self.assertEqual(sorted(got), sorted(names))
        from PIL import Image
        def mid(name):
            im = Image.open(got[name]).convert("RGB")
            return im.getpixel((im.width // 2, im.height // 2))
        warm, cold = mid("Cálido atardecer"), mid("Frío ártico")
        self.assertGreater(warm[0] - warm[2], 15)
        self.assertGreater(cold[2] - cold[0], 15)

    def test_sepia_tints_and_glow_does_not_color_gray(self):
        from pyedit import preview, catcolor
        from PIL import Image
        png = os.path.join(self.dir, "f2.png")
        preview.extract_frame(self.src, 0.2, png, 96)
        out = {}
        for name in ("Sepia", "Sueño brillante"):
            e = effects.new_entry("cat_color")
            catcolor.apply_look(e, name)
            o = os.path.join(self.dir, f"x{len(out)}.png")
            self.assertTrue(preview.apply_entries(png, [e], o))
            im = Image.open(o).convert("RGB")
            out[name] = im.getpixel((im.width // 2, im.height // 2))
        sepia = out["Sepia"]
        self.assertGreater(sepia[0] - sepia[2], 25)                        # marrón: desaturar y después teñir
        dream = out["Sueño brillante"]
        self.assertLess(max(dream) - min(dream), 30)                       # el resplandor aclara, no tiñe

    def test_raw_clip_still_ignores_effects_and_lower_tracks(self):
        from editor import motion_preview as mp
        p = Project(width=W, height=H)
        bg = TClip(id="bg", kind="video", track=0, start=0, path=self.src, src_in=0, src_out=1, src_len=1)
        fg = TClip(id="fg", kind="video", track=1, start=0, path=self.src, src_in=0, src_out=1, src_len=1)
        p.clips += [bg, fg]
        p.fx_edit("fg", "add", type="invert")
        png = mp.raw_clip_still(p, "fg", 0.2, 160)
        self.assertTrue(png)
        import io
        from PIL import Image
        px = Image.open(io.BytesIO(png)).convert("RGB").getpixel((40, 40))
        self.assertLess(abs(px[0] - 128), 10)                         # sin invertir
        self.assertIsNone(mp.raw_clip_still(p, "nope", 0.2, 160))
        self.assertTrue(p.clip("fg").effects)                         # el proyecto original no se toca


class EyedropperSampling(unittest.TestCase):
    def test_sample_png_and_exact_still_triggers_for_effects(self):
        import subprocess
        from pyedit import preview
        from editor import motion_preview as mp
        png = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                              "color=0x00ff00:s=64x36,drawbox=x=32:y=0:w=32:h=36:color=0xff0000:t=fill", "-frames:v", "1",
                              "-f", "image2pipe", "-c:v", "png", "-"], capture_output=True, check=True).stdout
        def near(hexa, hexb):
            return all(abs(int(hexa[i:i + 2], 16) - int(hexb[i:i + 2], 16)) <= 4 for i in (1, 3, 5))
        self.assertTrue(near(preview.sample_png(png, 0.25, 0.5), "#00ff00"))
        self.assertTrue(near(preview.sample_png(png, 0.75, 0.5), "#ff0000"))
        self.assertIsNone(preview.sample_png(png, 1.5, 0.5))
        self.assertIsNone(preview.sample_png(b"", 0.5, 0.5))
        p = Project(width=W, height=H)
        p.clips.append(TClip(id="a", kind="video", track=0, start=0, path="x.mp4", src_in=0, src_out=2, src_len=2))
        self.assertFalse(mp.any_motion_at(p, 0.5))
        p.fx_edit("a", "add", type="invert")
        self.assertTrue(mp.any_motion_at(p, 0.5))
        self.assertTrue(mp.needs_exact(p.clip("a"), 0.0))
