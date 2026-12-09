"""
Lógica de la línea de tiempo (SIN Qt): geometría, zoom, detección de clics,
arrastres (mover / recortar / cuchilla / selección por recuadro), imán (snap).

El widget de Qt solo traduce eventos del mouse a estas llamadas y dibuja lo que
aquí se calcula. Así toda la interacción se puede probar sin abrir una ventana.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

from pyedit import motion
from pyedit.project import EPS, TClip

from .controller import Controller

HEADER_W = 184          # ancho de la columna de nombres de pista
RULER_H = 28            # alto de la regla de tiempo
TRACK_H = 50            # alto de cada pista
GROUP_GAP = 10          # separación entre las pistas de video y las de audio
EDGE_PX = 7             # zona sensible para recortar en los bordes del clip
SNAP_PX = 9             # distancia (px) a la que el imán atrapa
MIN_PPS, MAX_PPS = 2.0, 1200.0
MIN_TRACK_H, MAX_TRACK_H = 34.0, 160.0
ONE_TRACK_MAX_H = 240.0     # una pista sola puede crecer más que el estándar (ondas, keyframes)
TRACK_EDGE_PX = 4           # borde de abajo de una cabecera: arrastrarlo cambia el alto de esa pista
TRACK_EXPANDED = 2.0        # doble clic en la cabecera: la pista pasa al doble del estándar (y vuelve)
CLIP_HEAD_H = 15            # franja con el nombre en cada clip
VOLUME_GRAB_PX = 6          # tolerancia (px) para agarrar la línea de volumen / opacidad
CTRL_GRAB_PX = 14           # con Ctrl pulsado la línea se atina mucho más fácil (Ctrl + clic = keyframe)
FADE_GRAB_PX = 7            # tolerancia (px) del tirador de fundido en la esquina de arriba del clip
KEY_SLIDE_PX = 5            # un keyframe no se mueve en el tiempo hasta arrastrarlo esto a un lado (subir/bajar limpio)
FADE_REST_PX = 10           # sin fundido, el tirador queda a esta distancia del borde (el borde es para recortar)
FADE_KINDS = ("video", "image", "text", "audio", "nest", "nest_audio")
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


def fmt_clock_frames(t: float, fps: float) -> str:
    """m:ss:ff para la regla muy ampliada (marcas de menos de un segundo): cada marca dice su fotograma."""
    fps = max(1.0, float(fps or 30.0))
    frames = int(round(max(0.0, t) * fps))
    whole, ff = divmod(frames, int(round(fps)))
    return f"{fmt_clock(whole)}:{ff:02d}"


# Extensiones de video: el audio que sale de uno de estos archivos se titula «nombre · Audio» en su pista.
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mts", ".m2ts", ".ts", ".wmv", ".flv", ".3gp", ".mpg",
              ".mpeg")


def clip_title(clip) -> str:
    """Lo que dice la cabecera de un clip en la línea de tiempo. En los textos el contenido ya se lee en el cuerpo:
    la cabecera dice «Texto» salvo que el clip tenga un nombre propio distinto."""
    if clip.kind == "text":
        first = (clip.text or "").split("\n")[0].strip()
        name = (clip.name or "").strip()
        return name if name and name != first else "Texto"
    if clip.kind == "adjust":
        return clip.name or "Capa de ajuste"
    if clip.kind in ("nest", "nest_audio"):
        name = clip.name or "Secuencia anidada"
        return f"{name} · Audio" if clip.kind == "nest_audio" else name
    title = clip.name or os.path.basename(clip.path or "") or clip.kind
    stem, ext = os.path.splitext(title)
    if clip.kind == "audio" and ext.lower() in VIDEO_EXTS:     # el sonido de un video no se llama «.mp4»
        return f"{stem} · Audio"
    return title


def fmt_tc(t: float, fps: float) -> str:
    """HH:MM:SS:FF, el contador de tiempo de los editores de video."""
    fps = max(1.0, fps)
    frames_total = int(round(max(0.0, t) * fps))
    f = frames_total % int(round(fps))
    s_total = frames_total // int(round(fps))
    return f"{s_total // 3600:02d}:{s_total % 3600 // 60:02d}:{s_total % 60:02d}:{f:02d}"


@dataclass
class Hit:
    kind: str                         # ruler | header | button | clip | edge_l | edge_r | fade_in | fade_out | volume | track | none
    clip_id: Optional[str] = None
    track: int = -1
    button: str = ""                  # "target" | "sync_lock" | "solo" | "enabled" | "locked"
    key_t: Optional[float] = None     # keyframe de volumen bajo el ratón (tiempo local del clip)


def track_buttons(kind: str) -> Tuple[str, ...]:
    """Botones de la cabecera de una pista. El solo (escuchar una pista aislada) es solo del audio: el video se oculta
    con su ojo."""
    if kind == "audio":
        return ("target", "sync_lock", "solo", "enabled", "locked")
    return ("target", "sync_lock", "enabled", "locked")


def clip_action_applies(kinds_prop, kinds) -> bool:
    """¿Va esta acción del clic derecho en estos clips? `kinds_prop`: tipos a los que se aplica, separados por comas
    (vacío o None = a todos)."""
    allowed = {k for k in str(kinds_prop or "").split(",") if k}
    return not allowed or bool(allowed & set(kinds))


def band_prop(c) -> Optional[str]:
    """La línea que se edita sobre el clip en la línea de tiempo: volumen en el audio, opacidad en lo que se ve."""
    if c.kind == "audio":
        return "volume"
    if c.kind in ("video", "image", "text"):
        return "opacity"
    return None


def band_max(prop: str) -> float:
    return MAX_CLIP_VOLUME if prop == "volume" else 1.0


class TimelineView:
    """Estado visual + interacción. Siempre lee `controller.project` (el objeto cambia al arrastrar)."""

    def __init__(self, controller: Controller):
        self.c = controller
        self.pps: float = 60.0                  # píxeles por segundo
        self.track_h: float = float(TRACK_H)    # alto de cada pista (Alt + rueda lo cambia)
        self.volume_readout: Optional[Tuple[float, float, float]] = None   # (volumen, x, y) mientras se arrastra la línea
        self._vol_orig: float = 1.0
        self._vol_keys: list = []
        self._drag_base: Optional[str] = None   # Ctrl + clic en la línea: estado de antes del keyframe nuevo (deshacer)
        self.ctrl_held = False                   # el widget lo pone al moverse el ratón (Ctrl: atinar a la línea)
        self.hover_id: Optional[str] = None      # clip bajo el ratón (se le dibujan los tiradores de fundido)
        self.readout_prop = "volume"             # qué enseña la etiqueta del arrastre (volumen / opacidad)
        self.fade_readout: Optional[Tuple[str, float, float, float]] = None   # (lado, segundos, x, y) al arrastrar un fundido
        self._band = "volume"
        self._fade_side = ""
        self._fade_orig = 0.0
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
        self._resize: Optional[Tuple[List[int], int, float, float, List[float]]] = None   # alto de pista que se arrastra
        self._layout_key: Optional[tuple] = None             # filas calculadas (ver _layout)
        self._layout_cache: Tuple[List[Tuple[int, float, float]], Dict[int, Tuple[float, float]]] = ([], {})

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

    def _layout(self) -> Tuple[List[Tuple[int, float, float]], Dict[int, Tuple[float, float]]]:
        """Filas de la secuencia: (pista, arriba, alto) de arriba abajo y {pista: (arriba, alto)}. El ratón y el pintado
        lo piden miles de veces: se calcula una vez y se rehace solo si cambia el desplazamiento, el alto estándar, o
        el tipo / el alto propio de alguna pista (la clave lo dice todo: así sirve aunque el proyecto se cambie entero)."""
        key = (self.scroll_y, self.track_h, [(t.kind, t.height_scale) for t in self.project.tracks])
        if key != self._layout_key:
            kinds = key[2]
            video = [i for i, (k, _) in enumerate(kinds) if k == "video"]
            audio = [i for i, (k, _) in enumerate(kinds) if k == "audio"]
            y = RULER_H - self.scroll_y
            rows: List[Tuple[int, float, float]] = []
            for r, tr in enumerate(list(reversed(video)) + audio):
                if r == len(video):
                    y += GROUP_GAP                         # entre el video y el audio
                h = max(MIN_TRACK_H, min(ONE_TRACK_MAX_H, self.track_h * kinds[tr][1]))
                rows.append((tr, y, h))
                y += h
            self._layout_key = key
            self._layout_cache = (rows, {tr: (top, h) for tr, top, h in rows})
        return self._layout_cache

    def row_h(self, track: int) -> float:
        """Alto de una pista: el estándar (`track_h`, el de los botones de altura) por lo que esa pista se aparta de él
        (arrastrando el borde de abajo de su cabecera)."""
        row = self._layout()[1].get(track)
        return row[1] if row is not None else self.track_h

    def rows(self) -> List[Tuple[int, float, float]]:
        """(pista, arriba, alto) de cada fila, de arriba abajo (entre el video y el audio queda GROUP_GAP)."""
        return self._layout()[0]

    def row_top(self, track: int) -> float:
        row = self._layout()[1].get(track)
        if row is None:
            raise ValueError(f"pista {track} fuera de la secuencia")
        return row[0]

    def content_height(self) -> int:
        return int(RULER_H + sum(h for _, _, h in self._layout()[0]) + GROUP_GAP)

    def max_scroll_y(self) -> float:
        return max(0.0, self.content_height() - self.height)

    def scroll_y_to(self, px: float) -> None:
        self.scroll_y = max(0.0, min(float(px), self.max_scroll_y()))

    def ensure_track_visible(self, track: int) -> bool:
        """Desplaza verticalmente lo justo para que se vea la pista. True si se movió."""
        top, h = self.row_top(track), self.row_h(track)
        before = self.scroll_y
        if top < RULER_H:
            self.scroll_y_to(self.scroll_y + (top - RULER_H))
        elif top + h > self.height:
            self.scroll_y_to(self.scroll_y + (top + h - self.height))
        return abs(self.scroll_y - before) > 0.5

    def fit_tracks(self, max_h: float = MAX_TRACK_H) -> None:
        """Ajusta la altura de las pistas para que quepan todas en la vista (entre el mínimo y `max_h`). Las que tienen
        alto propio conservan su proporción con el estándar."""
        scales = sum(t.height_scale for t in self.project.tracks) or 1.0
        self.set_track_height(min((self.height - RULER_H - GROUP_GAP - 2) / scales, max_h))
        self.scroll_y = 0.0

    def track_at_y(self, y: float) -> int:
        if y < RULER_H:
            return -1
        for tr, top, h in self.rows():
            if top <= y < top + h:
                return tr
        return -1

    def track_edge_at(self, x: float, y: float) -> int:
        """Pista cuyo borde de abajo está bajo el puntero en la columna de cabeceras (arrastrarlo cambia su alto), o -1.
        Cada pista tiene un solo borde para eso, el de abajo: la línea agarrada sigue al ratón y lo de arriba no se mueve."""
        if x >= HEADER_W or y < RULER_H:
            return -1
        for tr, top, h in self.rows():
            if abs(y - (top + h)) <= TRACK_EDGE_PX:
                return tr
        return -1

    def nearest_track_at_y(self, y: float, kind: str) -> int:
        """Pista del `kind` más cercana a la altura y (para soltar/arrastrar)."""
        idx = self.project.track_indices(kind)
        return min(idx, key=lambda t: abs(self.row_top(t) + self.row_h(t) / 2 - y))

    def x_of(self, t: float) -> float:
        return HEADER_W + t * self.pps - self.scroll_x

    def t_of(self, x: float) -> float:
        return (x - HEADER_W + self.scroll_x) / self.pps

    def clip_rect(self, c: TClip) -> Tuple[float, float, float, float]:
        return (self.x_of(c.start), self.row_top(c.track) + 2,
                max(2.0, c.duration * self.pps), self.row_h(c.track) - 4)

    def set_track_height(self, h: float) -> None:
        self.track_h = max(MIN_TRACK_H, min(MAX_TRACK_H, float(h)))
        self.scroll_y = min(self.scroll_y, self.max_scroll_y())

    def zoom_tracks(self, factor: float) -> None:
        self.set_track_height(self.track_h * factor)

    def volume_y_of(self, c: TClip, value: float) -> float:
        """Altura (px) de la línea dentro del clip. Volumen: 0 % abajo, 100 % al centro, 200 % arriba.
        Opacidad: 0 % abajo, 100 % arriba."""
        _, y, _, ch = self.clip_rect(c)
        top, height = y + CLIP_HEAD_H, ch - CLIP_HEAD_H
        top_v = band_max(band_prop(c) or "volume")
        return top + height * (1.0 - min(max(value, 0.0), top_v) / top_v)

    def volume_local_t(self, c: TClip, x: float) -> float:
        """Instante local del clip bajo la x (acotado al clip)."""
        return min(max(self.t_of(x) - c.start, 0.0), max(c.duration, 0.0))

    def volume_line_y(self, c: TClip, x: Optional[float] = None) -> float:
        """Altura de la línea de volumen; si tiene keyframes, la de la curva en la x indicada."""
        prop = band_prop(c) or "volume"
        if x is not None and motion.is_animated(c, prop):
            return self.volume_y_of(c, motion.value_at(c, prop, self.volume_local_t(c, x)))
        return self.volume_y_of(c, motion.value_at(c, prop, 0.0) if motion.is_animated(c, prop) else
                                motion.base_value(c, prop))

    def volume_key_at(self, c: TClip, x: float, y: float) -> Optional[float]:
        """El keyframe de volumen (tiempo local) bajo el ratón, si hay uno a menos de VOLUME_GRAB_PX + 2."""
        best = None
        for kt, kv, _interp in motion.keys(c, band_prop(c) or "volume"):
            kx, ky = self.x_of(c.start + kt), self.volume_y_of(c, kv)
            d = max(abs(kx - x), abs(ky - y))
            if d <= VOLUME_GRAB_PX + 2 and (best is None or d < best[0]):
                best = (d, kt)
        return best[1] if best else None

    # ---- tiradores de fundido -----------------------------------------------------------------------

    def fade_handles(self, c: TClip) -> Optional[Tuple[Tuple[float, float], Tuple[float, float]]]:
        """Dónde van los tiradores de fundido del clip: ((x de entrada, y), (x de salida, y)), en la franja del nombre.
        None si el clip es muy estrecho para tenerlos."""
        if c.kind not in FADE_KINDS:
            return None
        x, y, w, _ = self.clip_rect(c)
        if w < 4 * FADE_GRAB_PX:
            return None
        hy = y + CLIP_HEAD_H / 2
        # sin fundido, el tirador se aparta del borde: el borde mismo sigue siendo para recortar
        xi = x + min(c.fade_in * self.pps, w) if c.fade_in > 0 else x + FADE_REST_PX
        xo = x + w - min(c.fade_out * self.pps, w) if c.fade_out > 0 else x + w - FADE_REST_PX
        return (xi, hy), (xo, hy)

    def fade_handle_at(self, c: TClip, x: float, y: float) -> str:
        hs = self.fade_handles(c)
        if hs is None:
            return ""
        cx, cy, cw, _ = self.clip_rect(c)
        if not cy - 1 <= y <= cy + CLIP_HEAD_H + 1:
            return ""
        (xi, _), (xo, _) = hs
        gi = FADE_GRAB_PX if c.fade_in > 0 else FADE_REST_PX - 4      # en reposo: solo el cuadrado, nunca el borde
        go = FADE_GRAB_PX if c.fade_out > 0 else FADE_REST_PX - 4
        di, do = abs(x - xi), abs(x - xo)
        if di <= gi and di <= do and (c.fade_in > 0 or x >= cx + 4):
            return "fade_in"
        if do <= go and (c.fade_out > 0 or x <= cx + cw - 4):
            return "fade_out"
        return ""

    def _press_fade(self, h: Hit) -> None:
        clip = self.project.clip(h.clip_id)
        if clip is None:
            return
        if clip.id not in self.c.selection:
            self.c.select([clip.id])
        self._clip_id = clip.id
        self._fade_side = "in" if h.kind == "fade_in" else "out"
        self._fade_orig = clip.fade_in if self._fade_side == "in" else clip.fade_out
        self._token = self.c.begin_drag()
        self.mode = "fade"

    def _drag_fade(self, x: float, y: float) -> None:
        """Arrastrar el tirador hacia dentro alarga el fundido (desde / hacia negro, o el sonido que sube / baja)."""
        if not self._token or not self._clip_id:
            return
        clip = self.project.clip(self._clip_id)
        if clip is None:
            return
        dt = (x - self._press[0]) / self.pps
        other = clip.fade_out if self._fade_side == "in" else clip.fade_in
        v = self._fade_orig + (dt if self._fade_side == "in" else -dt)
        v = max(0.0, min(v, clip.duration - other))
        if v * self.pps < 3:                                    # casi en el borde: sin fundido
            v = 0.0
        fps = max(1.0, self.project.fps)
        v = round(round(v * fps) / fps, 4)                      # a fotogramas enteros
        self.fade_readout = (self._fade_side, v, x, y)
        cid, key = self._clip_id, ("fade_in" if self._fade_side == "in" else "fade_out")
        self.c.apply_drag(self._token, lambda p: p.set_props(cid, **{key: v}))

    def button_rect(self, track: int, button: str) -> Tuple[float, float, float, float]:
        y = self.row_top(track) + (self.row_h(track) - 20) / 2
        x = HEADER_W - {"target": 124, "sync_lock": 100, "solo": 76, "enabled": 52}.get(button, 28)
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
                label = (fmt_clock_frames(t, self.project.fps) if major < 1 else fmt_clock(t)) if is_major else None
                out.append((x, label, is_major))
            k += 1
        return out

    # ---- detección de clics ----------------------------------------------

    def hit(self, x: float, y: float) -> Hit:
        if y < RULER_H:
            return Hit("ruler")
        track = self.track_at_y(y)
        if x < HEADER_W:
            edge = self.track_edge_at(x, y)
            if edge >= 0:
                return Hit("track_height", track=edge)
            if track >= 0:
                for b in track_buttons(self.project.tracks[track].kind):
                    bx, by, bw, bh = self.button_rect(track, b)
                    if bx <= x <= bx + bw and by <= y <= by + bh:
                        return Hit("button", track=track, button=b)
                return Hit("header", track=track)
            return Hit("none")
        if track < 0:
            return Hit("none")
        clips = self.project.clips_on(track)
        if self.row_h(track) >= 42 and not self.project.tracks[track].locked and self.c.timeline_tool not in ("razor",):
            for c in clips:                                        # tiradores de fundido (esquinas de arriba)
                side = self.fade_handle_at(c, x, y)
                if side:
                    return Hit(side, c.id, track)
        edge = self.edge_at(clips, x)
        if edge is not None:
            return Hit("edge_l" if edge[1] == "start" else "edge_r", edge[0], track)
        for c in clips:
            cx, _, cw, _ = self.clip_rect(c)
            if cx - 1 <= x <= cx + cw + 1:
                if (band_prop(c) and cw >= 6 * EDGE_PX and self.row_h(track) >= 42
                        and not self.project.tracks[track].locked and self.c.timeline_tool != "razor"
                        and y >= self.clip_rect(c)[1] + CLIP_HEAD_H - 2):
                    key = self.volume_key_at(c, x, y)
                    if key is not None:
                        return Hit("volume", c.id, track, key_t=key)
                    grab = CTRL_GRAB_PX if self.ctrl_held else VOLUME_GRAB_PX
                    if abs(y - self.volume_line_y(c, x)) <= grab:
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
        Selección: Ctrl+Mayús = rolling, Ctrl = ripple, sin tecla = recorte normal."""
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
        self.hover_id = h.clip_id
        if h.kind == "track_height":
            return "row_resize"
        if h.kind in ("fade_in", "fade_out"):
            return "fade"
        if self.c.timeline_tool in ("hand", "zoom") and h.kind != "ruler":
            return "hand" if self.c.timeline_tool == "hand" else "zoom"
        if h.kind in ("edge_l", "edge_r"):
            tool = self.c.timeline_tool
            if tool == "razor":
                return "razor"
            if tool in ("slip", "slide", "track_forward"):
                return {"slip": "slip", "slide": "slide", "track_forward": "forward"}[tool]
            kind = self.trim_kind(tool, h.clip_id, "start" if h.kind == "edge_l" else "end", False, False)
            return {"roll": "roll", "stretch": "stretch", "ripple": "ripple" if tool == "ripple" else "resize"}.get(kind, "resize")
        if h.kind == "clip":
            return {"razor": "razor", "slip": "slip", "slide": "slide", "track_forward": "forward"}.get(self.c.timeline_tool, "move")
        if h.kind == "button":
            return "pointing"
        if h.kind == "volume":
            if self.ctrl_held:
                return "key_remove" if h.key_t is not None else "key_add"   # Ctrl: quitar / poner keyframe
            return "move" if h.key_t is not None else "vertical"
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

    def press(self, x: float, y: float, shift: bool = False, ctrl: bool = False, alt: bool = False) -> Hit:
        self.ctrl_held = ctrl
        h = self.hit(x, y)
        self._dup_alt = alt
        self._dup_map = {}
        self._press = (x, y)
        self.snap_guide = None
        self.mode = None
        if h.kind == "track_height":
            self._press_track_height(h.track, y, shift)
            return h

        tool = self.c.timeline_tool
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
        elif h.kind in ("fade_in", "fade_out"):
            self._press_fade(h)
        elif h.kind == "volume":
            self._press_volume(h, x, y, ctrl)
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

    # ---- alto de las pistas (borde de abajo de la cabecera) ---------------------------------------

    def _press_track_height(self, track: int, y: float, all_kind: bool) -> None:
        """Agarrar el borde de abajo de una cabecera: esa pista (con Mayús, todas las de su tipo, iguales) cambia de
        alto. La línea agarrada sigue al ratón: lo de arriba no se mueve y lo de abajo se corre."""
        kind = self.project.tracks[track].kind
        block = [(tr, top, h) for tr, top, h in self.rows() if self.project.tracks[tr].kind == kind]
        if all_kind:
            indices = [tr for tr, _, _ in block]
            pos = indices.index(track) + 1                 # cuántas pistas de su tipo hay hasta ella (incluida)
            top0 = block[0][1]
        else:
            indices, pos = [track], 1
            top0 = self.row_top(track)
        edge0 = self.row_top(track) + self.row_h(track)
        self.mode = "track_height"
        self._token = None                                # es vista: sin historial de deshacer (ver Controller.set_track_heights)
        # (pistas, posición, arriba del bloque en pantalla, desfase del clic, altos de antes para Esc). Lo de arriba queda
        # fijo en pantalla durante todo el arrastre: el alto depende solo de dónde está el ratón, nunca de sí mismo.
        self._resize = (indices, pos, top0, y - edge0, [t.height_scale for t in self.project.tracks])

    def _drag_track_height(self, y: float) -> None:
        if self._resize is None:
            return
        indices, pos, top0, off, _before = self._resize
        h = max(MIN_TRACK_H, min(ONE_TRACK_MAX_H, (y - off - top0) / pos))
        self.c.set_track_heights(indices, h / max(1.0, self.track_h), live=True)

    def _end_track_height(self, keep: bool) -> None:
        """Soltar (keep) o Esc (vuelven los altos de antes). Al final el desplazamiento se ajusta al alto nuevo."""
        resize, self._resize = self._resize, None
        if resize is None:
            return
        before = resize[4]
        if not keep:
            for t, scale in zip(self.project.tracks, before):
                t.height_scale = scale
        elif [t.height_scale for t in self.project.tracks] != before:
            self.c.track_heights_done()
        self.scroll_y_to(self.scroll_y)

    def toggle_track_height(self, track: int, all_kind: bool = False) -> None:
        """Doble clic en la cabecera: la pista (con Mayús, todas las de su tipo) pasa al doble del estándar, o vuelve
        al estándar si ya tenía un alto propio."""
        tracks = self.project.tracks
        if not 0 <= track < len(tracks):
            return
        indices = self.project.track_indices(tracks[track].kind) if all_kind else [track]
        scale = TRACK_EXPANDED if abs(tracks[track].height_scale - 1.0) < 0.01 else 1.0
        self.c.set_track_heights(indices, scale)
        self.scroll_y_to(self.scroll_y)

    def _press_volume(self, h: Hit, x: float, y: float, ctrl: bool = False) -> None:
        """Línea de volumen del clip de audio:
          * arrastrar la línea sube o baja todo el clip (con keyframes, toda la curva a la vez);
          * Ctrl + clic en la línea agrega un keyframe ahí (y se puede arrastrar sin soltar);
          * arrastrar un keyframe lo mueve (arriba/abajo = volumen, a los lados = tiempo); Ctrl + clic lo quita."""
        clip = self.project.clip(h.clip_id)
        if clip is None:
            return
        if clip.id not in self.c.selection:
            self.c.select([clip.id])
        self._clip_id = clip.id
        prop = self._band = self.readout_prop = band_prop(clip) or "volume"
        self._vol_orig = motion.base_value(clip, prop)
        self._vol_keys = [list(k) for k in motion.keys(clip, prop)]
        self._drag_base = None
        self._token = self.c.begin_drag()
        cid = clip.id
        if h.key_t is not None and ctrl:                       # Ctrl + clic en un keyframe: se quita
            kt = h.key_t
            self.c.apply_drag(self._token, lambda p: motion.remove_key(p.clip(cid), prop, kt))
            self.mode = "volume_key_removed"
            return
        if h.key_t is None and ctrl:                           # Ctrl + clic en la línea: keyframe nuevo
            kt = round(self.volume_local_t(clip, x), 4)
            val = motion.value_at(clip, prop, kt)
            self.c.apply_drag(self._token, lambda p: motion.add_key(p.clip(cid), prop, kt, val))
            self._drag_base = self._token                      # deshacer vuelve a antes del keyframe…
            self._token = self.c.snapshot()                    # …y el arrastre parte del keyframe ya creado
            h = Hit("volume", cid, h.track, key_t=kt)
        if h.key_t is not None:
            self.mode = "volume_key"
            self._key_t = h.key_t
            self._key_slide = False
            self._key_val = next((k[1] for k in motion.keys(self.project.clip(cid), prop)
                                  if abs(k[0] - h.key_t) < motion.KEY_EPS), 1.0)
        else:
            self.mode = "volume"

    def _drag_volume_key(self, x: float, y: float) -> None:
        """Mueve un keyframe de volumen: el valor con la altura y el tiempo a los lados (sin pasar a sus vecinos)."""
        if not self._token or not self._clip_id:
            return
        clip = self.project.clip(self._clip_id)
        if clip is None:
            return
        _, cy, _, ch = self.clip_rect(clip)
        body = max(1.0, ch - CLIP_HEAD_H)
        prop, top = self._band, band_max(self._band)
        vol = max(0.0, min(top, self._key_val + (self._press[1] - y) / body * top))
        if abs(vol - 1.0) < (0.05 if prop == "volume" else 0.015):   # se pega al 100 %
            vol = 1.0
        vol = round(vol, 3)
        dx = x - self._press[0]
        if abs(dx) > KEY_SLIDE_PX:                     # hasta aquí solo sube o baja: el temblor no lo corre de sitio
            self._key_slide = True
        new_t = self._key_t
        if getattr(self, "_key_slide", False):
            fps = max(1.0, self.project.fps)
            others = [k[0] for k in motion.keys(clip, prop) if abs(k[0] - self._key_t) >= motion.KEY_EPS]
            frame = 1.0 / fps
            lo = max([t + frame for t in others if t < self._key_t] + [0.0])
            hi = min([t - frame for t in others if t > self._key_t] + [clip.duration])
            new_t = self._key_t + dx / self.pps
            new_t = round(clip.start + new_t, 6)
            new_t = round(round(new_t * fps) / fps - clip.start, 6)          # a fotogramas enteros
            new_t = min(max(new_t, lo), max(lo, hi))
        self.volume_readout = (vol, x, y)
        cid, old_t = self._clip_id, self._key_t
        self.c.apply_drag(self._token, lambda p: motion.move_key(p.clip(cid), prop, old_t, new_t, vol))

    # ---- forma de la curva (clic derecho en la línea o en un keyframe) ----------------------------------

    def band_target(self, x: float, y: float) -> Optional[Tuple[str, str, Optional[float]]]:
        """(clip, propiedad, tiempo del keyframe o None) si (x, y) cae en la línea de opacidad / volumen de un clip."""
        held, self.ctrl_held = self.ctrl_held, False
        try:
            h = self.hit(x, y)
        finally:
            self.ctrl_held = held
        clip = self.project.clip(h.clip_id) if h.kind == "volume" else None
        if clip is None:
            return None
        return clip.id, band_prop(clip) or "volume", h.key_t

    def set_band_interp(self, clip_id: str, prop: str, interp: str, key_t: Optional[float] = None) -> bool:
        """Forma de la curva desde un keyframe (key_t) o en toda la curva (None): lineal, suave, mantener…"""
        clip = self.project.clip(clip_id)
        if clip is None or not motion.is_animated(clip, prop):
            return False
        what = "opacidad" if prop == "opacity" else "volumen"
        with self.c.transaction(f"Curva de {what}"):
            c = self.c.project.clip(clip_id)
            times = [key_t] if key_t is not None else [k[0] for k in motion.keys(c, prop)]
            for t in times:
                motion.set_interp(c, prop, t, interp)
        return True

    def add_band_key(self, clip_id: str, prop: str, x: float) -> Optional[float]:
        """Pone un keyframe en la línea en x (con el valor que ya tiene ahí). Devuelve su tiempo local."""
        clip = self.project.clip(clip_id)
        if clip is None:
            return None
        fps = max(1.0, self.project.fps)
        t = round(round(self.t_of(x) * fps) / fps - clip.start, 4)
        t = min(max(t, 0.0), clip.duration)
        what = "opacidad" if prop == "opacity" else "volumen"
        with self.c.transaction(f"Keyframe de {what}"):
            c = self.c.project.clip(clip_id)
            motion.add_key(c, prop, t, motion.value_at(c, prop, t))
        return t

    def remove_band_key(self, clip_id: str, prop: str, key_t: float) -> None:
        what = "opacidad" if prop == "opacity" else "volumen"
        with self.c.transaction(f"Quitar keyframe de {what}"):
            motion.remove_key(self.c.project.clip(clip_id), prop, key_t)

    def clear_band_keys(self, clip_id: str, prop: str) -> None:
        """Quita todos los keyframes de la línea; se queda el valor que había en el cabezal (o al principio)."""
        clip = self.project.clip(clip_id)
        if clip is None or not motion.is_animated(clip, prop):
            return
        t = min(max(self.c.playhead - clip.start, 0.0), clip.duration)
        what = "opacidad" if prop == "opacity" else "volumen"
        with self.c.transaction(f"Quitar keyframes de {what}"):
            motion.toggle_animation(self.c.project.clip(clip_id), prop, False, t)

    def _drag_volume(self, x: float, y: float) -> None:
        if not self._token or not self._clip_id:
            return
        clip = self.project.clip(self._clip_id)
        if clip is None:
            return
        _, cy, _, ch = self.clip_rect(clip)
        body = max(1.0, ch - CLIP_HEAD_H)
        prop, top = self._band, band_max(self._band)
        if self._vol_keys:                                 # con keyframes: toda la curva sube o baja junta
            delta = (self._press[1] - y) / body * top
            cid, ks = self._clip_id, self._vol_keys

            def shift(p) -> None:
                c = p.clip(cid)
                for kt, kv, _interp in ks:
                    motion.move_key(c, prop, kt, kt, round(max(0.0, min(top, kv + delta)), 3))
            first = max(0.0, min(top, ks[0][1] + delta))
            self.volume_readout = (round(first, 3), x, y)
            self.c.apply_drag(self._token, shift)
            return
        vol = self._vol_orig + (self._press[1] - y) / body * top
        vol = max(0.0, min(top, vol))
        if abs(vol - 1.0) < 0.1:                       # se "pega" al 100 %
            vol = 1.0
        vol = round(vol, 3)
        self.volume_readout = (vol, x, y)
        cid = self._clip_id
        self.c.apply_drag(self._token, lambda p: p.set_props(cid, **{prop: vol}))

    def _press_clip(self, h: Hit, x: float, shift: bool, ctrl: bool) -> None:
        clip = self.project.clip(h.clip_id)
        if clip is None:
            return
        if self.c.timeline_tool == "razor":
            t = self.snap_time(max(0.0, self.t_of(x)))
            self.c.razor(t, clip.id)
            return
        if self.c.timeline_tool == "track_forward":                           # A: este clip y todos los siguientes de su pista
            ids = {o.id for o in self.project.clips if o.track == clip.track and o.start >= clip.start - EPS}
            if shift or ctrl:                                         # Mayús: de todas las pistas
                ids = {o.id for o in self.project.clips if o.start >= clip.start - EPS}
            self.c.select(ids)
            h = Hit("clip", clip.id, clip.track)
        elif h.kind in ("edge_l", "edge_r") and self.c.timeline_tool in ("select", "ripple", "rolling", "rate") and (shift or ctrl):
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
        kind = self.trim_kind(self.c.timeline_tool, clip.id, which, shift, ctrl) if is_edge else ""
        if kind:
            self.mode = kind if kind != "stretch" else "stretch"
            self._edge = which
            self._orig_edge_t = clip.start if which == "start" else clip.end
            self._partner = self.roll_partner(clip.id, which) if kind == "roll" else None
        elif self.c.timeline_tool == "slip" and clip.kind in ("video", "audio"):
            self.mode = "slip"
        elif self.c.timeline_tool == "slide":
            self.mode = "slide"
            group = self.project.expand_linked({clip.id})
            self._orig = {c.id: (c.start, c.end) for c in self.project.clips if c.id in group}
        else:
            self.mode = "move"
            group = self.project.expand_linked(self.c.selection or {clip.id})
            self._orig = {c.id: (c.start, c.end) for c in self.project.clips if c.id in group}
            self._dup = bool(getattr(self, "_dup_alt", False))       # Alt + arrastrar: mueve una copia

    def drag(self, x: float, y: float) -> None:
        if self.mode == "track_height":
            self._drag_track_height(y)
        elif self.mode == "scrub":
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
        elif self.mode == "volume_key":
            self._drag_volume_key(x, y)
        elif self.mode == "fade":
            self._drag_fade(x, y)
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
        if getattr(self, "_dup", False):
            def dup_move(p):
                self._dup_map = p.duplicate(ids)                  # el original se queda; la copia es la que se mueve
                p.move(set(self._dup_map.values()), dt, dtrack, self._dup_map.get(primary))
            self.c.apply_drag(self._token, dup_move)
            return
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
        self.fade_readout = None
        self._token = None
        self._clip_id = None
        dup, self._dup = (getattr(self, "_dup", False) and mode == "move"), False
        if mode in ("volume_key", "volume_key_removed") and token:
            base, self._drag_base = self._drag_base, None
            what = "volumen" if self._band == "volume" else "opacidad"
            self.c.end_drag(base or token, f"Keyframe de {what}" if mode == "volume_key" else f"Quitar keyframe de {what}")
        elif mode == "fade" and token:
            self.c.end_drag(token, "Fundido")
        elif mode == "track_height":
            self._end_track_height(keep=True)
        elif mode in ("move", "trim", "ripple", "roll", "stretch", "slide", "slip", "volume") and token:
            if dup and self._dup_map:
                copies = [i for i in self._dup_map.values() if self.project.clip(i) is not None]
                if self.c.end_drag(token, "Duplicar"):
                    self.c.select(copies)
            else:
                self.c.end_drag(token)
        self._dup_map = {}

    def cancel(self) -> None:
        """Esc durante un arrastre: deja todo como estaba."""
        if self.mode == "track_height":
            self._end_track_height(keep=False)
        elif self.mode in ("move", "trim", "ripple", "roll", "stretch", "slide", "slip", "volume", "volume_key",
                           "volume_key_removed", "fade") and self._token:
            self.c.cancel_drag(self._drag_base or self._token)
        self._drag_base = None
        self.mode = None
        self.marquee = None
        self.snap_guide = None
        self.volume_readout = None
        self.fade_readout = None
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
