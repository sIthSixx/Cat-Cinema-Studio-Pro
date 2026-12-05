"""
Lógica de la línea de tiempo (SIN Qt): geometría, zoom, detección de clics,
arrastres (mover / recortar / cuchilla / selección por recuadro), imán (snap).

El widget de Qt solo traduce eventos del mouse a estas llamadas y dibuja lo que
aquí se calcula. Así toda la interacción se puede probar sin abrir una ventana.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Set, Tuple

from pyedit.project import EPS, TClip

from .controller import Controller

HEADER_W = 206          # ancho de la columna de nombres de pista
RULER_H = 28            # alto de la regla de tiempo
TRACK_H = 50            # alto de cada pista
GROUP_GAP = 10          # separación entre las pistas de video y las de audio
EDGE_PX = 7             # zona sensible para recortar en los bordes del clip
SNAP_PX = 9             # distancia (px) a la que el imán atrapa
MIN_PPS, MAX_PPS = 2.0, 1200.0
MIN_TRACK_H, MAX_TRACK_H = 34.0, 160.0
CLIP_HEAD_H = 15            # franja con el nombre en cada clip
VOLUME_GRAB_PX = 5          # tolerancia (px) para agarrar la línea de volumen
MAX_CLIP_VOLUME = 2.0       # la línea llega a 200 %
TAIL_SECONDS = 20.0     # espacio libre después del último clip

_RULER_STEPS: List[Tuple[float, int]] = [
    (0.04, 2), (0.1, 2), (0.2, 4), (0.5, 5), (1, 5), (2, 4), (5, 5), (10, 5), (15, 3),
    (30, 3), (60, 6), (120, 4), (300, 5), (600, 5), (1800, 6), (3600, 6),
]


def fmt_clock(t: float) -> str:
    """m:ss (o h:mm:ss) para las marcas de la regla."""
    t = max(0.0, t)
    s = int(round(t))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def fmt_tc(t: float, fps: float) -> str:
    """HH:MM:SS:FF, el contador de tiempo estilo Premiere."""
    fps = max(1.0, fps)
    frames_total = int(round(max(0.0, t) * fps))
    f = frames_total % int(round(fps))
    s_total = frames_total // int(round(fps))
    return f"{s_total // 3600:02d}:{s_total % 3600 // 60:02d}:{s_total % 60:02d}:{f:02d}"


@dataclass
class Hit:
    kind: str                         # ruler | header | button | clip | edge_l | edge_r | volume | track | none
    clip_id: Optional[str] = None
    track: int = -1
    button: str = ""                  # "target" | "sync_lock" | "solo" | "enabled" | "locked"


class TimelineView:
    """Estado visual + interacción. Siempre lee `controller.project` (el objeto cambia al arrastrar)."""

    def __init__(self, controller: Controller):
        self.c = controller
        self.pps: float = 60.0                  # píxeles por segundo
        self.track_h: float = float(TRACK_H)    # alto de cada pista (Alt + rueda lo cambia)
        self.volume_readout: Optional[Tuple[float, float, float]] = None   # (volumen, x, y) mientras se arrastra la línea
        self._vol_orig: float = 1.0
        self.scroll_x: float = 0.0              # píxeles desplazados (solo el área de clips)
        self.scroll_y: float = 0.0              # desplazamiento vertical de las pistas (la regla no se mueve)
        self.width: int = 900
        self.height: int = 300
        # estado de interacción (el widget lo dibuja)
        self.mode: Optional[str] = None
        self.marquee: Optional[Tuple[float, float, float, float]] = None   # x0, y0, x1, y1
        self.snap_guide: Optional[float] = None                           # tiempo del imán activo
        self.drop_hint: Optional[Tuple[float, int, float]] = None         # (t, pista, duración)
        self.drop_hints: List[Tuple[float, int, float, str]] = []        # (t, pista, duración, etiqueta) de cada componente
        self._token: Optional[str] = None
        self._press: Tuple[float, float] = (0.0, 0.0)
        self._orig: Dict[str, Tuple[float, float]] = {}
        self._clip_id: Optional[str] = None
        self._edge: str = ""
        self._partner: Optional[str] = None
        self._orig_edge_t: float = 0.0
        self._base_selection: Set[str] = set()
        self._pan_from: Tuple[float, float] = (0.0, 0.0)

    # ---- proyecto / geometría ------------------------------------------

    @property
    def project(self):
        return self.c.project

    def set_viewport(self, width: int, height: int) -> None:
        self.width, self.height = int(width), int(height)
        self.scroll_x = min(self.scroll_x, self.max_scroll())
        self.scroll_y = min(self.scroll_y, self.max_scroll_y())

    def display_order(self) -> List[int]:
        """Índices de pistas de arriba hacia abajo: V3 V2 V1 A1 A2 A3."""
        p = self.project
        return list(reversed(p.track_indices("video"))) + p.track_indices("audio")

    def row_top(self, track: int) -> float:
        order = self.display_order()
        r = order.index(track)
        n_video = len(self.project.track_indices("video"))
        return RULER_H - self.scroll_y + r * self.track_h + (GROUP_GAP if r >= n_video else 0)

    def content_height(self) -> int:
        n = len(self.project.tracks)
        return int(RULER_H + n * self.track_h + GROUP_GAP)

    def max_scroll_y(self) -> float:
        return max(0.0, self.content_height() - self.height)

    def scroll_y_to(self, px: float) -> None:
        self.scroll_y = max(0.0, min(float(px), self.max_scroll_y()))

    def ensure_track_visible(self, track: int) -> bool:
        """Desplaza verticalmente lo justo para que se vea la pista. True si se movió."""
        top = self.row_top(track)
        before = self.scroll_y
        if top < RULER_H:
            self.scroll_y_to(self.scroll_y + (top - RULER_H))
        elif top + self.track_h > self.height:
            self.scroll_y_to(self.scroll_y + (top + self.track_h - self.height))
        return abs(self.scroll_y - before) > 0.5

    def fit_tracks(self, max_h: float = MAX_TRACK_H) -> None:
        """Ajusta la altura de las pistas para que quepan todas en la vista (entre el mínimo y `max_h`)."""
        n = max(1, len(self.project.tracks))
        self.set_track_height(min((self.height - RULER_H - GROUP_GAP - 2) / n, max_h))
        self.scroll_y = 0.0

    def track_at_y(self, y: float) -> int:
        if y < RULER_H:
            return -1
        for tr in self.display_order():
            top = self.row_top(tr)
            if top <= y < top + self.track_h:
                return tr
        return -1

    def nearest_track_at_y(self, y: float, kind: str) -> int:
        """Pista del `kind` más cercana a la altura y (para soltar/arrastrar)."""
        idx = self.project.track_indices(kind)
        return min(idx, key=lambda t: abs(self.row_top(t) + self.track_h / 2 - y))

    def x_of(self, t: float) -> float:
        return HEADER_W + t * self.pps - self.scroll_x

    def t_of(self, x: float) -> float:
        return (x - HEADER_W + self.scroll_x) / self.pps

    def clip_rect(self, c: TClip) -> Tuple[float, float, float, float]:
        return (self.x_of(c.start), self.row_top(c.track) + 2,
                max(2.0, c.duration * self.pps), self.track_h - 4)

    def set_track_height(self, h: float) -> None:
        self.track_h = max(MIN_TRACK_H, min(MAX_TRACK_H, float(h)))
        self.scroll_y = min(self.scroll_y, self.max_scroll_y())

    def zoom_tracks(self, factor: float) -> None:
        self.set_track_height(self.track_h * factor)

    def volume_line_y(self, c: TClip) -> float:
        """Altura (px) de la línea de volumen de un clip de audio: 0 % abajo, 100 % al centro, 200 % arriba."""
        _, y, _, ch = self.clip_rect(c)
        top, height = y + CLIP_HEAD_H, ch - CLIP_HEAD_H
        return top + height * (1.0 - min(max(c.volume, 0.0), MAX_CLIP_VOLUME) / MAX_CLIP_VOLUME)

    def button_rect(self, track: int, button: str) -> Tuple[float, float, float, float]:
        y = self.row_top(track) + (self.track_h - 20) / 2
        x = HEADER_W - {"target": 132, "sync_lock": 106, "solo": 80, "enabled": 54}.get(button, 28)
        return (x, y, 22, 20)

    # ---- zoom y desplazamiento ------------------------------------------

    def content_seconds(self) -> float:
        view_s = max(1.0, (self.width - HEADER_W) / self.pps)
        return max(self.project.duration + TAIL_SECONDS, view_s)

    def max_scroll(self) -> float:
        return max(0.0, self.content_seconds() * self.pps - (self.width - HEADER_W))

    def scroll_to(self, px: float) -> None:
        self.scroll_x = max(0.0, min(px, self.max_scroll()))

    def zoom(self, factor: float, anchor_x: Optional[float] = None) -> None:
        if anchor_x is None:
            anchor_x = HEADER_W + (self.width - HEADER_W) / 2
        t_anchor = self.t_of(anchor_x)
        self.pps = max(MIN_PPS, min(MAX_PPS, self.pps * factor))
        self.scroll_x = 0.0
        self.scroll_to(t_anchor * self.pps - (anchor_x - HEADER_W))

    def fit(self) -> None:
        dur = max(self.project.duration, 5.0)
        self.pps = max(MIN_PPS, min(MAX_PPS, (self.width - HEADER_W - 40) / dur))
        self.scroll_x = 0.0

    def ensure_visible(self, t: float) -> bool:
        """Desplaza para que el instante t quede a la vista (seguir el cabezal). True si se movió."""
        x = self.x_of(t)
        left, right = HEADER_W + 20, self.width - 40
        if left <= x <= right:
            return False
        before = self.scroll_x
        self.scroll_to(t * self.pps - (right - HEADER_W) * 0.25)
        return abs(self.scroll_x - before) > 0.5

    def ruler_ticks(self) -> List[Tuple[float, Optional[str], bool]]:
        """[(x, etiqueta|None, es_mayor)] visibles en pantalla."""
        major, div = next(((s, d) for s, d in _RULER_STEPS if s * self.pps >= 90), _RULER_STEPS[-1])
        minor = major / div
        t0 = max(0.0, self.t_of(HEADER_W))
        t1 = self.t_of(self.width)
        out = []
        k = int(t0 // minor)
        while k * minor <= t1 + minor:
            t = k * minor
            is_major = abs((t / major) - round(t / major)) < 1e-6
            x = self.x_of(t)
            if x >= HEADER_W - 1:
                out.append((x, fmt_clock(t) if is_major else None, is_major))
            k += 1
        return out

    # ---- detección de clics ----------------------------------------------

    def hit(self, x: float, y: float) -> Hit:
        if y < RULER_H:
            return Hit("ruler")
        track = self.track_at_y(y)
        if x < HEADER_W:
            if track >= 0:
                for b in ("target", "sync_lock", "solo", "enabled", "locked"):
                    bx, by, bw, bh = self.button_rect(track, b)
                    if bx <= x <= bx + bw and by <= y <= by + bh:
                        return Hit("button", track=track, button=b)
                return Hit("header", track=track)
            return Hit("none")
        if track < 0:
            return Hit("none")
        clips = self.project.clips_on(track)
        edge = self.edge_at(clips, x)
        if edge is not None:
            return Hit("edge_l" if edge[1] == "start" else "edge_r", edge[0], track)
        for c in clips:
            cx, _, cw, _ = self.clip_rect(c)
            if cx - 1 <= x <= cx + cw + 1:
                if (c.kind == "audio" and cw >= 6 * EDGE_PX and self.track_h >= 42
                        and abs(y - self.volume_line_y(c)) <= VOLUME_GRAB_PX
                        and not self.project.tracks[track].locked and self.c.tool != "razor"):
                    return Hit("volume", c.id, track)
                return Hit("clip", c.id, track)
        return Hit("track", track=track)

    def marker_at(self, x: float, y: float) -> Optional[dict]:
        """El marcador de secuencia bajo el puntero en la regla (su pentágono o su banda de duración), el de arriba si hay varios."""
        if y >= RULER_H or x < HEADER_W:
            return None
        for m in reversed(self.project.markers):
            mx = self.x_of(m["t"])
            if abs(x - mx) <= 6 and y <= 14:
                return m
            dur = m.get("dur", 0.0)
            if dur > 0 and mx <= x <= self.x_of(m["t"] + dur) and 2 <= y <= 10:
                return m
        return None

    @staticmethod
    def edge_zone(width: float) -> Optional[float]:
        """Zona sensible (px, a cada lado de un borde) de un clip de `width` px: un tercio del clip como mucho EDGE_PX, así el
        tercio central de un clip estrecho sigue moviéndolo. None si el clip no tiene ancho útil (zoom muy lejano)."""
        return min(float(EDGE_PX), width / 3.0) if width > 0 else None

    def edge_at(self, clips, x: float) -> Optional[Tuple[str, str]]:
        """El borde de clip que agarra un puntero en x: (clip_id, 'start'|'end') o None. Dentro del clip gana a fuera (en un
        corte, el lado del puntero elige el clip), luego el borde más cercano; en un empate exacto (justo sobre el corte)
        gana la entrada del clip posterior."""
        best: Optional[Tuple[bool, float, bool, str, str]] = None
        for c in clips:
            cx, _, cw, _ = self.clip_rect(c)
            zone = self.edge_zone(cw)
            if zone is None:
                continue
            for which, d in (("start", x - cx), ("end", cx + cw - x)):
                if not -zone <= d <= zone:
                    continue
                cand = (d >= 0, abs(d), which == "start", c.id, which)
                if best is None or (cand[0], -cand[1], cand[2]) > (best[0], -best[1], best[2]):
                    best = cand
        return (best[3], best[4]) if best else None

    def roll_partner(self, clip_id: str, edge: str) -> Optional[str]:
        """El clip pegado al otro lado del corte de `edge` (para el rolling), o None si no hay con quién rodar."""
        c = self.project.clip(clip_id)
        if c is None:
            return None
        cut = c.start if edge == "start" else c.end
        for o in self.project.clips_on(c.track):
            if o.id != c.id and abs((o.end if edge == "start" else o.start) - cut) <= EPS:
                return o.id
        return None

    def trim_kind(self, tool: str, edge_clip: str, edge: str, shift: bool, ctrl: bool) -> str:
        """Qué recorte empieza un clic en un borde: 'trim' | 'ripple' | 'roll' | 'stretch' | '' (la herramienta no recorta ahí).
        Selección: Ctrl+Mayús = rolling, Ctrl = ripple, sin tecla = recorte normal (como Premiere)."""
        if tool == "select":
            kind = "roll" if (ctrl and shift) else "ripple" if ctrl else "trim"
        elif tool == "ripple":
            kind = "ripple"
        elif tool == "rolling":
            kind = "roll"
        elif tool == "rate":
            kind = "stretch"
        else:
            return ""
        if kind == "roll" and self.roll_partner(edge_clip, edge) is None:
            return "trim"                                     # nada contra lo que rodar
        return kind

    def cursor_for(self, x: float, y: float) -> str:
        """'arrow' | 'resize' | 'move' | 'razor' | 'pointing' (el widget lo traduce a QCursor)."""
        h = self.hit(x, y)
        if self.c.tool in ("hand", "zoom") and h.kind != "ruler":
            return "hand" if self.c.tool == "hand" else "zoom"
        if h.kind in ("edge_l", "edge_r"):
            tool = self.c.tool
            if tool == "razor":
                return "razor"
            if tool in ("slip", "slide", "track_forward"):
                return {"slip": "slip", "slide": "slide", "track_forward": "forward"}[tool]
            kind = self.trim_kind(tool, h.clip_id, "start" if h.kind == "edge_l" else "end", False, False)
            return {"roll": "roll", "stretch": "stretch"}.get(kind, "resize")
        if h.kind == "clip":
            return {"razor": "razor", "slip": "slip", "slide": "slide", "track_forward": "forward"}.get(self.c.tool, "move")
        if h.kind == "button":
            return "pointing"
        if h.kind == "volume":
            return "vertical"
        return "arrow"

    # ---- imán -----------------------------------------------------------------

    def _snap(self, edges: List[float], exclude: Set[str]) -> Tuple[float, Optional[float]]:
        if not self.c.snap_enabled:
            return 0.0, None
        tol = SNAP_PX / self.pps
        best: Optional[Tuple[float, float]] = None
        for p in self.c.snap_points(exclude):
            for e in edges:
                d = p - e
                if abs(d) <= tol and (best is None or abs(d) < abs(best[0])):
                    best = (d, p)
        return best if best else (0.0, None)

    def snap_time(self, t: float, exclude: Set[str] = frozenset()) -> float:
        d, _ = self._snap([t], set(exclude))
        return t + d

    # ---- interacción: presionar / arrastrar / soltar -------------------------

    def press(self, x: float, y: float, shift: bool = False, ctrl: bool = False) -> Hit:
        h = self.hit(x, y)
        self._press = (x, y)
        self.snap_guide = None
        self.mode = None

        tool = self.c.tool
        if tool in ("hand", "zoom") and h.kind not in ("ruler", "button") and x >= HEADER_W:
            if tool == "hand":                                        # Mano (H): arrastrar desplaza la secuencia
                self.mode = "pan"
                self._pan_from = (self.scroll_x, self.scroll_y)
            else:                                                     # Zoom (Z): clic acerca, Mayús + clic aleja
                self.zoom(0.7 if shift else 1.45, x)
            return h

        if h.kind == "ruler":
            self.mode = "scrub"
            marker = self.marker_at(x, y)
            self.c.set_playhead(marker["t"] if marker else max(0.0, self.t_of(x)))      # clic en un marcador: el cabezal salta a su inicio
        elif h.kind == "button":
            self.c.toggle_track(h.track, h.button)
        elif h.kind == "volume":
            self._press_volume(h, y)
        elif h.kind in ("clip", "edge_l", "edge_r"):
            self._press_clip(h, x, shift, ctrl)
        elif h.kind == "track":
            self.mode = "marquee"
            self._base_selection = set(self.c.selection) if (shift or ctrl) else set()
            if not (shift or ctrl):
                self.c.select([])
                if h.track >= 0:                                      # clic en un hueco: queda seleccionado (Mayús+Supr lo cierra)
                    self.c.select_gap(h.track, self.t_of(x))
            self.marquee = (x, y, x, y)
        elif h.kind == "none" and x >= HEADER_W:
            self.c.select([])
        return h

    def _press_volume(self, h: Hit, y: float) -> None:
        clip = self.project.clip(h.clip_id)
        if clip is None:
            return
        if clip.id not in self.c.selection:
            self.c.select([clip.id])
        self.mode = "volume"
        self._clip_id = clip.id
        self._vol_orig = clip.volume
        self._token = self.c.begin_drag()

    def _drag_volume(self, x: float, y: float) -> None:
        if not self._token or not self._clip_id:
            return
        clip = self.project.clip(self._clip_id)
        if clip is None:
            return
        _, cy, _, ch = self.clip_rect(clip)
        body = max(1.0, ch - CLIP_HEAD_H)
        vol = self._vol_orig + (self._press[1] - y) / body * MAX_CLIP_VOLUME
        vol = max(0.0, min(MAX_CLIP_VOLUME, vol))
        if abs(vol - 1.0) < 0.1:                       # se "pega" al 100 %
            vol = 1.0
        vol = round(vol, 3)
        self.volume_readout = (vol, x, y)
        cid = self._clip_id
        self.c.apply_drag(self._token, lambda p: p.set_props(cid, volume=vol))

    def _press_clip(self, h: Hit, x: float, shift: bool, ctrl: bool) -> None:
        clip = self.project.clip(h.clip_id)
        if clip is None:
            return
        if self.c.tool == "razor":
            t = self.snap_time(max(0.0, self.t_of(x)))
            self.c.razor(t, clip.id)
            return
        if self.c.tool == "track_forward":                           # A: este clip y todos los siguientes de su pista
            ids = {o.id for o in self.project.clips if o.track == clip.track and o.start >= clip.start - EPS}
            if shift or ctrl:                                         # Mayús: de todas las pistas
                ids = {o.id for o in self.project.clips if o.start >= clip.start - EPS}
            self.c.select(ids)
            h = Hit("clip", clip.id, clip.track)
        elif h.kind in ("edge_l", "edge_r") and self.c.tool in ("select", "ripple", "rolling", "rate") and (shift or ctrl):
            if clip.id not in self.c.selection:                        # Ctrl/Mayús en un borde elige el tipo de recorte, no alterna la selección
                self.c.select([clip.id])
        elif shift or ctrl:
            self.c.select([clip.id], toggle=True)
        elif clip.id not in self.c.selection:
            self.c.select([clip.id])
        if self.project.tracks[clip.track].locked:
            return
        self._clip_id = clip.id
        self._token = self.c.begin_drag()
        is_edge = h.kind in ("edge_l", "edge_r")
        which = "start" if h.kind == "edge_l" else "end"
        kind = self.trim_kind(self.c.tool, clip.id, which, shift, ctrl) if is_edge else ""
        if kind:
            self.mode = kind if kind != "stretch" else "stretch"
            self._edge = which
            self._orig_edge_t = clip.start if which == "start" else clip.end
            self._partner = self.roll_partner(clip.id, which) if kind == "roll" else None
        elif self.c.tool == "slip" and clip.kind in ("video", "audio"):
            self.mode = "slip"
        elif self.c.tool == "slide":
            self.mode = "slide"
            group = self.project.expand_linked({clip.id})
            self._orig = {c.id: (c.start, c.end) for c in self.project.clips if c.id in group}
        else:
            self.mode = "move"
            group = self.project.expand_linked(self.c.selection or {clip.id})
            self._orig = {c.id: (c.start, c.end) for c in self.project.clips if c.id in group}

    def drag(self, x: float, y: float) -> None:
        if self.mode == "scrub":
            self.c.set_playhead(max(0.0, self.t_of(x)))
        elif self.mode == "move":
            self._drag_move(x, y)
        elif self.mode == "trim":
            self._drag_trim(x)
        elif self.mode == "ripple":
            self._drag_ripple(x)
        elif self.mode == "roll":
            self._drag_roll(x)
        elif self.mode == "stretch":
            self._drag_stretch(x)
        elif self.mode == "slide":
            self._drag_slide(x)
        elif self.mode == "slip":
            self._drag_slip(x)
        elif self.mode == "pan":
            fx, fy = self._pan_from
            self.scroll_to(fx - (x - self._press[0]))
            self.scroll_y_to(fy - (y - self._press[1]))
        elif self.mode == "volume":
            self._drag_volume(x, y)
        elif self.mode == "marquee":
            self._drag_marquee(x, y)

    def _drag_move(self, x: float, y: float) -> None:
        if not self._token or not self._clip_id:
            return
        dt = (x - self._press[0]) / self.pps
        edges = [e + dt for s_e in self._orig.values() for e in s_e]
        adj, point = self._snap(edges, set(self._orig))
        dt += adj
        self.snap_guide = point

        prim = self.project.clip(self._clip_id)
        dtrack = 0
        if prim is not None:
            kind = self.project.tracks[prim.track].kind
            cur = self.nearest_track_at_y(y, kind)
            idx = self.project.track_indices(kind)
            dtrack = idx.index(cur) - idx.index(prim.track)
        ids, primary = set(self._orig), self._clip_id
        self.c.apply_drag(self._token, lambda p: p.move(ids, dt, dtrack, primary))

    def _drag_trim(self, x: float) -> None:
        if not self._token or not self._clip_id:
            return
        want = self._orig_edge_t + (x - self._press[0]) / self.pps
        adj, point = self._snap([want], {self._clip_id})
        want += adj
        self.snap_guide = point
        delta = want - self._orig_edge_t
        cid, edge = self._clip_id, self._edge
        self.c.apply_drag(self._token, lambda p: p.trim(cid, edge, delta))

    def _drag_ripple(self, x: float) -> None:
        if not self._token or not self._clip_id:
            return
        delta = (x - self._press[0]) / self.pps
        cid, edge = self._clip_id, self._edge
        self.c.apply_drag(self._token, lambda p: p.ripple_edge(cid, edge, delta))

    def _drag_roll(self, x: float) -> None:
        if not self._token or not self._clip_id:
            return
        want = self._orig_edge_t + (x - self._press[0]) / self.pps
        adj, point = self._snap([want], {self._clip_id, self._partner or ""})
        want += adj
        self.snap_guide = point
        delta = want - self._orig_edge_t
        cid, edge = self._clip_id, self._edge
        self.c.apply_drag(self._token, lambda p: p.roll(cid, edge, delta))

    def _drag_stretch(self, x: float) -> None:
        if not self._token or not self._clip_id:
            return
        want = self._orig_edge_t + (x - self._press[0]) / self.pps
        adj, point = self._snap([want], {self._clip_id})
        want += adj
        self.snap_guide = point
        delta = want - self._orig_edge_t
        cid, edge = self._clip_id, self._edge
        self.c.apply_drag(self._token, lambda p: p.rate_stretch(cid, edge, delta))

    def _drag_slide(self, x: float) -> None:
        if not self._token or not self._clip_id:
            return
        dt = (x - self._press[0]) / self.pps
        edges = [e + dt for s_e in self._orig.values() for e in s_e]
        adj, point = self._snap(edges, set(self._orig))
        dt += adj
        self.snap_guide = point
        cid = self._clip_id
        self.c.apply_drag(self._token, lambda p: p.slide(cid, dt))

    def _drag_slip(self, x: float) -> None:
        if not self._token or not self._clip_id:
            return
        clip = self.project.clip(self._clip_id)
        speed = clip.speed if clip is not None else 1.0
        delta = -(x - self._press[0]) / self.pps * speed              # arrastrar a la derecha muestra material anterior
        cid = self._clip_id
        self.c.apply_drag(self._token, lambda p: p.slip(cid, delta))

    def _drag_marquee(self, x: float, y: float) -> None:
        x0, y0 = self._press
        self.marquee = (x0, y0, x, y)
        left, right = sorted((x0, x))
        top, bottom = sorted((y0, y))
        ids = set()
        for c in self.project.clips:
            cx, cy, cw, ch = self.clip_rect(c)
            if cx < right and cx + cw > left and cy < bottom and cy + ch > top:
                ids.add(c.id)
        self.c.select(self._base_selection | ids)

    def release(self, x: float, y: float) -> None:
        mode, token = self.mode, self._token
        self.mode = None
        self.marquee = None
        self.snap_guide = None
        self.volume_readout = None
        self._token = None
        self._clip_id = None
        if mode in ("move", "trim", "ripple", "roll", "stretch", "slide", "slip", "volume") and token:
            self.c.end_drag(token)

    def cancel(self) -> None:
        """Esc durante un arrastre: deja todo como estaba."""
        if self.mode in ("move", "trim", "ripple", "roll", "stretch", "slide", "slip", "volume") and self._token:
            self.c.cancel_drag(self._token)
        self.mode = None
        self.marquee = None
        self.snap_guide = None
        self.volume_readout = None
        self._token = None

    # ---- soltar archivos desde el panel de medios -------------------------------

    def drop_preview(self, x: float, y: float, duration: float, kind: str) -> None:
        """Muestra dónde caería el archivo (kind = 'video' | 'audio')."""
        t = self.snap_time(max(0.0, self.t_of(x)))
        self.drop_hint = (t, self.nearest_track_at_y(y, kind), duration)

    def drop_preview_parts(self, x: float, y: float, duration: float, components: List[str]) -> None:
        """Indicadores de destino al arrastrar desde el monitor de origen: uno por componente (video y/o audio),
        cada uno sobre la pista de su clase más cercana, todos al mismo instante (así se conserva la sincronía)."""
        t = self.snap_time(max(0.0, self.t_of(x)))
        labels = {"video": "Video", "audio": "Audio"}
        self.drop_hints = [(t, self.nearest_track_at_y(y, kind), duration, labels[kind]) for kind in components]
        self.drop_hint = self.drop_hints[0][:3] if self.drop_hints else None

    def drop_payload(self, path: str, x: float, y: float, mode: str, src_in: float, src_out: Optional[float]) -> List[str]:
        """Inserta lo arrastrado desde el monitor de origen: solo video, solo audio o ambos, con el rango marcado."""
        self.drop_hint, self.drop_hints = None, []
        t = self.snap_time(max(0.0, self.t_of(x)))
        kind = "audio" if mode == "audio" else "video"
        track = self.nearest_track_at_y(y, kind)
        return self.c.insert_media(path, track, t, src_in, src_out, parts=mode)

    def clear_drop_preview(self) -> None:
        self.drop_hint = None
        self.drop_hints = []

    def drop_media(self, path: str, x: float, y: float, kind_hint: str = "video") -> List[str]:
        """Inserta el archivo donde se soltó. `kind_hint`: la pista más cercana de ese tipo."""
        self.drop_hint, self.drop_hints = None, []
        t = self.snap_time(max(0.0, self.t_of(x)))
        track = self.nearest_track_at_y(y, kind_hint)
        return self.c.insert_media(path, track, t)
