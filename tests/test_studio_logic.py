"""
Pruebas de la lógica de la interfaz (sin Qt): controlador, línea de tiempo, reproducción, SRT.

    python -m unittest tests.test_studio_logic -v
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor.controller import Controller  # noqa: E402
from editor.playback_logic import fade_gain, frame_at  # noqa: E402
from editor.timeline_logic import (HEADER_W, RULER_H, TRACK_H, TimelineView, fmt_clock,  # noqa: E402
                                   fmt_tc)
from pyedit.project import Project, TClip, new_id  # noqa: E402
from pyedit.srt import parse_srt  # noqa: E402


def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def vclip(track, start, length, src_len=30.0, name="v", **kw):
    return TClip(new_id(), "video", track, start, "x.mp4", 0.0, length, src_len, name=name, **kw)


class Base(unittest.TestCase):
    def make(self):
        c = Controller(Project(width=640, height=360, fps=30))
        v = TimelineView(c)
        v.set_viewport(1000, 400)
        return c, v

    def mid(self, v, clip):
        x, y, w, h = v.clip_rect(clip)
        return x + w / 2, y + h / 2


# --------------------------------------------------------------------------

class SrtTests(unittest.TestCase):
    def test_parse_variants(self):
        txt = ("﻿1\r\n00:00:01,000 --> 00:00:02,500\r\nHola <i>mundo</i>\r\n\r\n"
               "00:00:03,000 --> 00:00:04,000\r\nSin numero\r\nDos lineas\r\n\r\n"
               "3\n00:00:05,000 --> 00:00:04,000\nmalo\n")
        cues = parse_srt(txt)
        self.assertEqual(cues, [(1.0, 2.5, "Hola mundo"), (3.0, 4.0, "Sin numero\nDos lineas")])

    def test_import_srt_makes_text_clips(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.srt"
            f.write_text("1\n00:00:01,000 --> 00:00:03,000\nUno\n\n2\n00:00:04,000 --> 00:00:05,500\nDos\n",
                         encoding="utf-8")
            c = Controller(Project())
            self.assertEqual(c.import_srt(str(f)), 2)
            texts = sorted((x for x in c.project.clips if x.kind == "text"), key=lambda x: x.start)
            self.assertEqual([(t.start, round(t.duration, 3), t.text, t.position) for t in texts],
                             [(1.0, 2.0, "Uno", "bottom"), (4.0, 1.5, "Dos", "bottom")])
            self.assertEqual({t.track for t in texts}, {2})            # V3
            c.undo()
            self.assertFalse(c.project.clips)                           # un solo paso de deshacer


class TimecodeTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(fmt_tc(0, 30), "00:00:00:00")
        self.assertEqual(fmt_tc(61.5, 30), "00:01:01:15")
        self.assertEqual(fmt_tc(3600 + 2 + 1 / 30, 30), "01:00:02:01")
        self.assertEqual(fmt_clock(65), "1:05")
        self.assertEqual(fmt_clock(3725), "1:02:05")


class GeometryTests(Base):
    def test_rows_and_hit_testing(self):
        c, v = self.make()
        self.assertEqual(v.display_order(), [2, 1, 0, 3, 4, 5])           # V3 V2 V1 A1 A2 A3
        self.assertLess(v.row_top(2), v.row_top(0))                        # V3 arriba de V1
        self.assertGreater(v.row_top(3), v.row_top(0) + TRACK_H)          # hueco entre video y audio
        for tr in range(6):
            y = v.row_top(tr) + TRACK_H / 2
            self.assertEqual(v.track_at_y(y), tr)
        self.assertEqual(v.track_at_y(RULER_H - 1), -1)

        clip = vclip(0, 2.0, 4.0)
        c.project.place(clip)
        x, y, w, h = v.clip_rect(clip)
        self.assertAlmostEqual(v.t_of(v.x_of(2.0)), 2.0)
        self.assertEqual(v.hit(x + w / 2, y + 5).kind, "clip")
        self.assertEqual(v.hit(x + 2, y + 5).kind, "edge_l")
        self.assertEqual(v.hit(x + w - 2, y + 5).kind, "edge_r")
        self.assertEqual(v.hit(x + w + 50, y + 5).kind, "track")
        self.assertEqual(v.hit(300, 5).kind, "ruler")
        self.assertEqual(v.hit(20, y + 5).kind, "header")
        bx, by, bw, bh = v.button_rect(0, "locked")
        hit = v.hit(bx + 3, by + 3)
        self.assertEqual((hit.kind, hit.button, hit.track), ("button", "locked", 0))

    def test_zoom_keeps_anchor_and_fit(self):
        c, v = self.make()
        c.project.place(vclip(0, 0.0, 30.0))
        v.zoom(1.0)
        ax = HEADER_W + 400
        v.scroll_to(300)
        t_before = v.t_of(ax)
        v.zoom(2.0, ax)
        self.assertAlmostEqual(v.t_of(ax), t_before, places=6)
        v.zoom(1e6)
        self.assertLessEqual(v.pps, 1200)
        v.zoom(1e-9)
        self.assertGreaterEqual(v.pps, 2.0)
        v.fit()
        self.assertAlmostEqual(v.x_of(30.0), v.width - 40, delta=1)
        self.assertEqual(v.scroll_x, 0.0)

    def test_ruler_ticks_and_follow_playhead(self):
        c, v = self.make()
        v.pps = 60
        ticks = v.ruler_ticks()
        labels = [t[1] for t in ticks if t[1]]
        self.assertIn("0:00", labels)
        self.assertIn("0:02", labels)                    # a 60 px/s etiqueta cada 2 s (>= 90 px)
        xs = [t[0] for t in ticks if t[1]]
        self.assertTrue(all(b - a >= 89 for a, b in zip(xs, xs[1:])))
        self.assertTrue(all(t[0] >= HEADER_W - 1 for t in ticks))
        v.pps = 5
        self.assertTrue(len([t for t in v.ruler_ticks() if t[1]]) < 15)
        v.pps = 60
        c.project.place(vclip(0, 0.0, 120.0))
        self.assertTrue(v.ensure_visible(90.0))
        self.assertTrue(HEADER_W <= v.x_of(90.0) <= v.width)


class InteractionTests(Base):
    def test_move_with_undo_and_cancel(self):
        c, v = self.make()
        a = vclip(0, 1.0, 2.0)
        c.project.place(a)
        x, y = self.mid(v, a)
        v.press(x, y)
        self.assertIn(a.id, c.selection)
        v.drag(x + 2.0 * v.pps, y)
        self.assertAlmostEqual(c.project.clip(a.id).start, 3.0, places=3)
        v.release(x + 2.0 * v.pps, y)
        self.assertAlmostEqual(c.project.clip(a.id).start, 3.0, places=3)
        self.assertEqual(len(c._undo), 1)
        c.undo()
        self.assertAlmostEqual(c.project.clip(a.id).start, 1.0, places=3)

        v.press(x, y)                                   # cancelar con Esc deja todo igual
        v.drag(x + 100, y)
        v.cancel()
        self.assertAlmostEqual(c.project.clip(a.id).start, 1.0, places=3)

    def test_move_to_other_track_and_not_across_kinds(self):
        c, v = self.make()
        a = vclip(0, 1.0, 2.0)
        c.project.place(a)
        x, y = self.mid(v, a)
        v.press(x, y)
        y_v2 = v.row_top(1) + TRACK_H / 2
        v.drag(x, y_v2)
        v.release(x, y_v2)
        self.assertEqual(c.project.clip(a.id).track, 1)
        x, y = self.mid(v, c.project.clip(a.id))
        v.press(x, y)
        y_audio = v.row_top(3) + TRACK_H / 2                       # una pista de audio: no debe pasar
        v.drag(x, y_audio)
        v.release(x, y_audio)
        self.assertEqual(c.project.tracks[c.project.clip(a.id).track].kind, "video")

    def test_snap_to_neighbor_edge(self):
        c, v = self.make()
        v.pps = 100
        a, b = vclip(0, 1.0, 2.0), vclip(0, 10.0, 2.0)
        c.project.place(a)
        c.project.place(b)
        x, y = self.mid(v, a)
        v.press(x, y)
        # dejarlo a 3 px de distancia del clip B -> el imán lo pega al borde (termina en 10.0)
        target_start = 10.0 - 2.0 - 3 / v.pps
        v.drag(x + (target_start - 1.0) * v.pps, y)
        self.assertAlmostEqual(c.project.clip(a.id).end, 10.0, places=3)
        self.assertIsNotNone(v.snap_guide)
        v.release(x, y)
        c2, v2 = self.make()                              # con el imán apagado no se pega
        v2.pps = 100
        c2.snap_enabled = False
        a2, b2 = vclip(0, 1.0, 2.0), vclip(0, 10.0, 2.0)
        c2.project.place(a2)
        c2.project.place(b2)
        x, y = self.mid(v2, a2)
        v2.press(x, y)
        v2.drag(x + (target_start - 1.0) * v2.pps, y)
        self.assertNotAlmostEqual(c2.project.clip(a2.id).end, 10.0, places=3)

    def test_trim_edges_and_source_limit(self):
        c, v = self.make()
        v.pps = 100
        a = vclip(0, 5.0, 2.0, src_len=3.0)               # solo 1 s de material extra a la derecha
        a.src_in = 0.5
        a.src_out = 2.5
        c.project.place(a)
        x, y, w, h = v.clip_rect(a)
        v.press(x + w - 2, y + 5)                          # borde derecho
        v.drag(x + w + 400, y + 5)                         # intenta estirar 4 s
        v.release(x + w + 400, y + 5)
        self.assertAlmostEqual(c.project.clip(a.id).src_out, 3.0, places=3)     # tope = fin del archivo
        a = c.project.clip(a.id)
        x, y, w, h = v.clip_rect(a)
        v.press(x + 2, y + 5)                              # borde izquierdo: acortar 0.5 s
        v.drag(x + 2 + 0.5 * v.pps, y + 5)
        v.release(x + 2 + 0.5 * v.pps, y + 5)
        a = c.project.clip(a.id)
        self.assertAlmostEqual(a.start, 5.5, places=2)
        self.assertAlmostEqual(a.src_in, 1.0, places=2)

    def test_razor_and_selection_modes(self):
        c, v = self.make()
        a = vclip(0, 0.0, 6.0)
        c.project.place(a)
        c.set_tool("razor")
        x, y, w, h = v.clip_rect(a)
        v.press(x + 2.0 * v.pps, y + 10)
        parts = sorted(c.project.clips_on(0), key=lambda k: k.start)
        self.assertEqual(len(parts), 2)
        self.assertAlmostEqual(parts[1].start, 2.0, places=1)
        c.undo()
        self.assertEqual(len(c.project.clips_on(0)), 1)
        c.set_tool("select")
        v.press(x + 50, y + 10)
        v.release(x + 50, y + 10)
        v.press(x + 80, y + 10, shift=True)               # shift sobre el seleccionado lo quita
        v.release(x + 80, y + 10)
        self.assertEqual(c.selection, set())

    def test_marquee_selects_intersecting_clips(self):
        c, v = self.make()
        a, b, d = vclip(0, 1.0, 2.0), vclip(1, 2.0, 2.0), vclip(0, 40.0, 2.0)
        for k in (a, b, d):
            c.project.place(k)
        x0 = v.x_of(0.5)
        y0 = v.row_top(1) - 2                            # arriba de V2
        v.press(x0, y0)
        self.assertEqual(v.mode, "marquee")
        v.drag(v.x_of(3.0), v.row_top(0) + TRACK_H - 5)
        self.assertEqual(c.selection, {a.id, b.id})
        v.release(0, 0)
        self.assertIsNone(v.marquee)

    def test_header_buttons_and_scrub(self):
        c, v = self.make()
        bx, by, _, _ = v.button_rect(0, "enabled")
        v.press(bx + 2, by + 2)
        self.assertFalse(c.project.tracks[0].enabled)
        v.press(300, 10)
        self.assertEqual(v.mode, "scrub")
        v.drag(HEADER_W + 5 * v.pps, 10)
        self.assertAlmostEqual(c.playhead, 5.0, places=3)
        v.drag(-500, 10)
        self.assertEqual(c.playhead, 0.0)

    def test_solo_button_isolates_the_track(self):
        c, v = self.make()
        n_audio = len(c.project.track_indices("audio"))          # el solo es de las pistas de audio
        self.assertGreaterEqual(n_audio, 2)
        v0, v1 = c.project.track_indices("audio")[:2]
        bx, by, _, _ = v.button_rect(v0, "solo")
        self.assertEqual(v.hit(bx + 2, by + 2).button, "solo")
        v.press(bx + 2, by + 2)
        self.assertTrue(c.project.tracks[v0].solo)
        self.assertTrue(c.project.track_active(v0))
        self.assertFalse(c.project.track_active(v1))
        c.undo()
        self.assertTrue(c.project.track_active(v1))

    def test_locked_track_cannot_be_dragged(self):
        c, v = self.make()
        a = vclip(0, 1.0, 2.0)
        c.project.place(a)
        c.project.tracks[0].locked = True
        x, y = self.mid(v, a)
        v.press(x, y)
        v.drag(x + 200, y)
        v.release(x + 200, y)
        self.assertAlmostEqual(c.project.clip(a.id).start, 1.0, places=3)


class MediaInteractionTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        v = ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
        ff("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30", "-f", "lavfi", "-i", "sine=frequency=440",
           "-t", "4", *v, "-c:a", "aac", str(d / "av.mp4"))
        ff("-f", "lavfi", "-i", "sine=frequency=660", "-t", "3", str(d / "tono.wav"))
        cls.av, cls.wav = str(d / "av.mp4"), str(d / "tono.wav")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_drop_creates_linked_pair_and_moves_together(self):
        c, v = self.make()
        v.pps = 100
        x = v.x_of(2.0)
        y = v.row_top(0) + TRACK_H / 2
        ids = v.drop_media(self.av, x, y, "video")
        self.assertEqual(len(ids), 2)
        vid = next(k for k in c.project.clips if k.kind == "video")
        aud = next(k for k in c.project.clips if k.kind == "audio")
        self.assertAlmostEqual(vid.start, 2.0, places=2)
        self.assertEqual((vid.track, aud.track), (0, 3))
        self.assertEqual(vid.link, aud.link)
        mx, my = self.mid(v, vid)                                  # mover el de video arrastra el de audio
        v.press(mx, my)
        v.drag(mx + 100, my)
        v.release(mx + 100, my)
        self.assertAlmostEqual(c.project.clip(vid.id).start, 3.0, places=2)
        self.assertAlmostEqual(c.project.clip(aud.id).start, 3.0, places=2)
        self.assertEqual(len(c._undo), 2)                            # soltar + mover

    def test_drop_audio_goes_to_nearest_audio_track(self):
        c, v = self.make()
        y = v.row_top(4) + TRACK_H / 2                              # A2
        ids = v.drop_media(self.wav, v.x_of(1.0), y, "audio")
        self.assertEqual(c.project.clip(ids[0]).track, 4)

    def test_drop_preview(self):
        c, v = self.make()
        v.drop_preview(v.x_of(3.0), v.row_top(1) + 5, 4.0, "video")
        t, track, dur = v.drop_hint
        self.assertEqual((round(t, 2), track, dur), (3.0, 1, 4.0))
        v.clear_drop_preview()
        self.assertIsNone(v.drop_hint)


class PlaybackLogicTests(unittest.TestCase):
    def test_frame_state(self):
        p = Project()
        base = vclip(0, 0.0, 10.0)
        top = vclip(1, 4.0, 2.0)
        img = TClip(new_id(), "image", 2, 5.0, "i.png", 0.0, 3.0)
        txt = TClip(new_id(), "text", 1, 8.0, "", 0.0, 1.0, text="hola")
        au = TClip(new_id(), "audio", 3, 2.0, "x.mp4", 1.0, 5.0, 30.0, volume=0.5, fade_in=1.0, fade_out=1.0)
        for k in (base, top, img, txt, au):
            p.place(k)
        s = frame_at(p, 1.0)
        self.assertEqual(s.visual.id, base.id)
        self.assertEqual(s.audio, [])
        s = frame_at(p, 4.5)
        self.assertEqual(s.visual.id, top.id)                       # V2 tapa a V1
        self.assertAlmostEqual(s.visual_position, 0.5)
        s = frame_at(p, 5.5)
        self.assertEqual(s.visual.id, img.id)                        # V3 (imagen) arriba de todo
        s = frame_at(p, 8.5)
        self.assertEqual([t.text for t in s.texts], ["hola"])
        s = frame_at(p, 2.5)                                          # a mitad del fundido de entrada
        self.assertEqual(len(s.audio), 1)
        self.assertAlmostEqual(s.audio[0].gain, 0.25, places=3)      # 0.5 * (0.5/1.0)
        self.assertAlmostEqual(s.audio[0].position, 1.5, places=3)
        self.assertAlmostEqual(fade_gain(au, 4.5), 1.0, places=3)    # el fundido de salida es 5.0-6.0
        self.assertAlmostEqual(fade_gain(au, 5.5), 0.5, places=3)
        p.tracks[3].enabled = False
        self.assertEqual(frame_at(p, 3.5).audio, [])                  # pista silenciada
        p.tracks[0].enabled = False
        self.assertIsNone(frame_at(p, 1.0).visual)                    # pista oculta -> negro


if __name__ == "__main__":
    unittest.main()
