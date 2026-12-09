"""Herramienta Texto sobre el monitor de Programa (Qt).

Con la herramienta activa (T) se dibuja un recuadro en el monitor: al soltar, el texto se crea en la línea de tiempo (en
el cabezal, en la primera pista de video libre por encima de lo que se ve) y se escribe ahí mismo, sobre la imagen. Un
clic sin arrastrar crea un texto de una línea en ese punto; un clic sobre un texto que ya existe lo edita (también con
doble clic desde la herramienta de selección).

Todo (crear + escribir) es UN paso de deshacer. Si el texto queda vacío, no se crea nada. Mientras se escribe, el texto
del clip se oculta en el render y se ve el del editor, para que no salga doble ni con retraso.
"""
from __future__ import annotations

from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QTextOption
from PySide6.QtWidgets import QFrame, QPlainTextEdit, QWidget

from pyedit import motion
from pyedit.project import DEFAULT_TEXT_DURATION, EPS, Project, TClip, new_id

from .controller import Controller
from .theme import current as theme_current

MIN_DRAG_PX = 6                      # menos que esto es un clic (texto de una línea en ese punto)
EDGE = {"left": 0.05, "top": 0.08}   # márgenes de las posiciones fijas (los mismos que el render)


# --------------------------------------------------------------------------
# Geometría (en píxeles del proyecto)
# --------------------------------------------------------------------------

def default_size(proj: Project) -> int:
    return max(12, int(round(64 * proj.height / 1080.0)))


def text_font(clip: TClip, px: float) -> QFont:
    f = QFont(clip.font or "Arial")
    f.setPixelSize(max(1, int(round(px))))
    f.setBold(bool(clip.bold))
    f.setItalic(bool(clip.italic))
    return f


def measure(clip: TClip, text: str, size: float) -> Tuple[float, float]:
    """Ancho y alto del texto (varias líneas) con su fuente, en píxeles del proyecto."""
    fm = QFontMetricsF(text_font(clip, size))
    lines = (text or " ").split("\n")
    w = max(fm.horizontalAdvance(line) for line in lines)
    return w, fm.height() * len(lines)


def _base_xy(position: str, W: float, H: float, tw: float, th: float) -> Tuple[float, float]:
    left, top = W * EDGE["left"], H * EDGE["top"]
    xs = {"left": left, "center": (W - tw) / 2, "right": W - tw - left}
    ys = {"top": top, "center": (H - th) / 2, "bottom": H - th - top}
    if position == "center":
        return xs["center"], ys["center"]
    if position in ("top", "bottom"):
        return xs["center"], ys[position]
    v, _, h = position.partition("-")
    return xs.get(h, xs["center"]), ys.get(v, ys["center"])


def text_rect(clip: TClip, proj: Project, t_local: float, text: Optional[str] = None) -> Tuple[float, float, float, float]:
    """Dónde se dibuja el texto del clip (x, y, ancho, alto) en píxeles del proyecto, como lo pone el render."""
    size = clip.size * motion.value_at(clip, "scale", t_local) / 100.0
    tw, th = measure(clip, clip.text if text is None else text, size)
    x, y = _base_xy(clip.position, proj.width, proj.height, tw, th)
    x += motion.value_at(clip, "pos_x", t_local) * proj.width
    y += motion.value_at(clip, "pos_y", t_local) * proj.height
    return x, y, tw, th


def wrap(clip: TClip, text: str, size: float, width: float) -> str:
    """Parte en líneas lo que no cabe en `width` (recuadro de párrafo): el render escribe los saltos tal cual."""
    if width <= 0:
        return text
    fm = QFontMetricsF(text_font(clip, size))
    out: List[str] = []
    for para in text.split("\n"):
        line = ""
        for word in para.split(" "):
            cand = word if not line else f"{line} {word}"
            if line and fm.horizontalAdvance(cand) > width:
                out.append(line)
                line = word
            else:
                line = cand
        out.append(line)
    return "\n".join(out)


def place_text(p: Project, clip_id: str, t0: float, x: float, y: float, size: int) -> TClip:
    """Clip de texto nuevo con su esquina arriba a la izquierda en (x, y) del proyecto: en el cabezal y en la primera
    pista de video libre por encima de lo que se ve ahí (nunca pisa otro clip)."""
    t1 = t0 + DEFAULT_TEXT_DURATION
    vids = p.track_indices("video")
    busy = [c.track for c in p.clips if p.tracks[c.track].kind == "video" and c.start < t1 - EPS and c.end > t0 + EPS]
    above = [i for i in vids if not busy or i > max(busy)]
    track = p._free_track("video", above, t0, t1) if above else p.add_track("video")
    if busy and track <= max(busy):
        track = p.add_track("video")
    clip = TClip(clip_id, "text", track, max(0.0, t0), "", 0.0, DEFAULT_TEXT_DURATION, name="Texto", text="",
                 size=int(size), position="top-left")
    p.clips.append(clip)
    motion.set_value(clip, "pos_x", x / p.width - EDGE["left"], 0.0)
    motion.set_value(clip, "pos_y", y / p.height - EDGE["top"], 0.0)
    return clip


# --------------------------------------------------------------------------
# Editor sobre el monitor
# --------------------------------------------------------------------------

class InlineTextEditor(QPlainTextEdit):
    """Caja de escritura sobre la imagen: Intro = nueva línea; Esc, Ctrl+Intro o clic fuera = terminar."""

    def __init__(self, on_done: Callable[[], None], parent=None):
        super().__init__(parent)
        self.setObjectName("InlineText")
        self._on_done = on_done
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(2)
        self.textChanged.connect(self._grow)
        self.min_w = 40
        self.hide()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape or (e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                                            and e.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self._on_done()
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e) -> None:
        super().focusOutEvent(e)
        if self.isVisible():
            self._on_done()

    def _grow(self) -> None:
        """Sin recuadro de párrafo la caja crece con lo que escribes; con recuadro solo crece hacia abajo."""
        fm = QFontMetricsF(self.font())
        lines = self.toPlainText().split("\n") or [""]
        h = int(fm.height() * max(1, self.document().size().height() if self.wrap_on else len(lines))) + 8
        if not self.wrap_on:
            w = int(max(fm.horizontalAdvance(line) for line in lines) + fm.averageCharWidth() * 2 + 8)
            self.resize(max(self.min_w, w), h)
        else:
            self.resize(self.width(), max(self.height(), h))

    wrap_on = False


class TextToolOverlay(QWidget):
    """Capa del monitor de Programa con la herramienta Texto activa: arrastrar = recuadro, clic = punto o editar."""

    def __init__(self, controller: Controller, stage, parent=None):
        super().__init__(parent)
        self.setObjectName("TextToolOverlay")
        self.c = controller
        self.stage = stage
        self.accent = QColor(theme_current()["accent"])
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self._press: Optional[QPointF] = None
        self._now: Optional[QPointF] = None
        self._token: Optional[str] = None
        self._edit: Optional[dict] = None              # id, nuevo, recuadro, tamaño, t local, texto de antes
        self._over: Optional[TClip] = None             # el texto bajo el clic
        self._move: Optional[dict] = None              # arrastre de un texto en curso
        self.editor = InlineTextEditor(self.finish, parent)
        controller.subscribe(self._on_event)
        self.hide()

    # ---- estado -----------------------------------------------------------------------------------

    def _on_event(self, event: str) -> None:
        if event == "tool":
            on = self.c.tool == "text"
            if not on and self._edit is not None:
                self.finish()
            self.setVisible(on)
            if on:
                self.setGeometry(self.parentWidget().rect())
                self.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._edit is not None:
            self._place_editor()

    # ---- conversión monitor <-> proyecto --------------------------------------------------------------

    def _k(self) -> Tuple[QRect, float]:
        fr = self.stage.frame_rect()
        return fr, fr.width() / max(1.0, float(self.c.project.width))

    def to_proj(self, pt: QPointF) -> Tuple[float, float]:
        fr, k = self._k()
        return (pt.x() - fr.x()) / k, (pt.y() - fr.y()) / k

    def to_view(self, x: float, y: float) -> QPointF:
        fr, k = self._k()
        return QPointF(fr.x() + x * k, fr.y() + y * k)

    def text_at(self, pt: QPointF) -> Optional[TClip]:
        """El texto visible bajo el punto (el de la pista más alta), con un margen para atinar fácil."""
        x, y = self.to_proj(pt)
        pad = 16 * self.c.project.height / 1080.0
        best = None
        for clip in self.c.project.texts_at(self.c.playhead):
            rx, ry, rw, rh = text_rect(clip, self.c.project, self.c.local_time(clip))
            if rx - pad <= x <= rx + rw + pad and ry - pad <= y <= ry + rh + pad:
                if best is None or clip.track > best.track:
                    best = clip
        return best

    # ---- ratón ---------------------------------------------------------------------------------------

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            e.ignore()
            return
        if self._edit is not None:
            self.finish()
        self._press = self._now = e.position()
        self._over = self.text_at(self._press)              # sobre un texto: clic = editar, arrastrar = moverlo
        e.accept()

    def mouseMoveEvent(self, e) -> None:
        if self._press is not None:
            self._now = e.position()
            if self._over is not None and self._move is None:
                d = self._now - self._press
                if abs(d.x()) >= MIN_DRAG_PX or abs(d.y()) >= MIN_DRAG_PX:
                    self.begin_move(self._press)
            if self._move is not None:
                self.move_to(self._now, bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            else:
                self.update()
        elif self._move is None:
            self.setCursor(Qt.CursorShape.SizeAllCursor if self.text_at(e.position()) is not None
                           else Qt.CursorShape.IBeamCursor)
        e.accept()

    def mouseReleaseEvent(self, e) -> None:
        if self._press is None:
            e.ignore()
            return
        a, b = self._press, e.position()
        self._press = self._now = None
        self.update()
        if self._move is not None:
            self.end_move()
            e.accept()
            return
        if abs(b.x() - a.x()) < MIN_DRAG_PX and abs(b.y() - a.y()) < MIN_DRAG_PX:
            hit = self.text_at(a)
            if hit is not None:
                self.edit(hit.id)
            else:
                self.create(a.x(), a.y(), None)
        else:
            self.create(min(a.x(), b.x()), min(a.y(), b.y()), (abs(b.x() - a.x()), abs(b.y() - a.y())))
        e.accept()

    def paintEvent(self, event) -> None:
        if self._press is None or self._now is None or self._move is not None or self._over is not None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(self.accent, 1.5, Qt.PenStyle.DashLine)
        p.setPen(pen)
        fill = QColor(self.accent)
        fill.setAlpha(28)
        p.setBrush(fill)
        p.drawRect(QRectF(self._press, self._now).normalized())
        p.end()

    # ---- mover un texto (también desde la herramienta de selección) -------------------------------------

    def selected_box(self) -> Optional[QRectF]:
        """Recuadro en el monitor del texto seleccionado que se ve en el cabezal (None si no hay o se está escribiendo)."""
        clip = self.c.inspected_clip()
        if clip is None or clip.kind != "text" or self._edit is not None \
                or clip not in self.c.project.texts_at(self.c.playhead):
            return None
        moving = self._move is not None and self._move["id"] == clip.id
        x, y, w, h = text_rect(clip, self.c.project, self.c.local_time(clip), self._move["text"] if moving else None)
        pad = 8 * self.c.project.height / 1080.0
        return QRectF(self.to_view(x - pad, y - pad), self.to_view(x + w + pad, y + h + pad))

    def begin_move(self, pt: QPointF) -> bool:
        clip = self.text_at(pt)
        if clip is None or self._edit is not None:
            return False
        tl = self.c.local_time(clip)
        self.c.select([clip.id])
        self._move = {"id": clip.id, "t": tl, "start": self.to_proj(pt), "text": clip.text, "d": (0.0, 0.0),
                      "x": motion.value_at(clip, "pos_x", tl), "y": motion.value_at(clip, "pos_y", tl),
                      "token": self.c.begin_drag(), "moved": False}
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        return True

    def _move_run(self, text: str) -> Callable[[Project], None]:
        m = self._move
        dx, dy = m["d"]

        def run(p: Project) -> None:
            clip = p.clip(m["id"])
            if clip is not None:
                motion.set_value(clip, "pos_x", m["x"] + dx, m["t"])
                motion.set_value(clip, "pos_y", m["y"] + dy, m["t"])
                clip.text = text
        return run

    def move_to(self, pt: QPointF, straight: bool = False) -> None:
        """Lleva el texto con el ratón. Con Mayús solo se mueve en horizontal o en vertical. Mientras se arrastra, el
        texto se dibuja aquí mismo al instante (el render lo deja de dibujar): sigue al ratón sin retraso."""
        m = self._move
        if m is None:
            return
        proj = self.c.project
        x, y = self.to_proj(pt)
        dx, dy = (x - m["start"][0]) / proj.width, (y - m["start"][1]) / proj.height
        if straight:
            if abs(dx) * proj.width >= abs(dy) * proj.height:
                dy = 0.0
            else:
                dx = 0.0
        m["d"], m["moved"] = (dx, dy), True
        self.c.apply_drag(m["token"], self._move_run(""))
        self.parentWidget().update()
        self.update()

    def end_move(self) -> None:
        """Suelta el texto: todo el arrastre es un solo paso de deshacer."""
        m = self._move
        if m is not None:
            if m["moved"]:
                self.c.apply_drag(m["token"], self._move_run(m["text"]))
            self._move = None
            self.c.end_drag(m["token"], "Mover texto")
            self.c.select([m["id"]])
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.parentWidget().update()

    def paint_moving(self, p: QPainter) -> bool:
        """Dibuja el texto que se arrastra donde está el ratón, con su fuente, color y fondo, recortado al cuadro de
        la secuencia (nunca se sale de la imagen). False si no se está moviendo ninguno."""
        m = self._move
        if m is None or not m["moved"]:
            return False
        clip = self.c.project.clip(m["id"])
        if clip is None:
            return False
        proj = self.c.project
        fr, k = self._k()
        size = clip.size * motion.value_at(clip, "scale", m["t"]) / 100.0
        x, y, w, h = text_rect(clip, proj, m["t"], m["text"])
        font = text_font(clip, size * k)
        fm = QFontMetricsF(font)
        p.save()
        p.setClipRect(fr)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        tl = self.to_view(x, y)
        if clip.box:
            pad = max(4, int(16 * proj.height / 1080.0)) * k
            p.fillRect(QRectF(tl.x() - pad, tl.y() - pad, w * k + 2 * pad, h * k + 2 * pad), QColor(0, 0, 0, 128))
        p.setFont(font)
        color = QColor(clip.color) if QColor(clip.color).isValid() else QColor("white")
        for i, line in enumerate(m["text"].split("\n")):
            base = tl.y() + fm.ascent() + i * fm.height()
            if not clip.box:                                   # el borde oscuro del render, aproximado
                p.setPen(QColor(0, 0, 0, 204))
                for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    p.drawText(QPointF(tl.x() + ox, base + oy), line)
            p.setPen(color)
            p.drawText(QPointF(tl.x(), base), line)
        p.restore()
        return True

    # ---- crear y editar --------------------------------------------------------------------------------

    def create(self, vx: float, vy: float, box: Optional[Tuple[float, float]]) -> str:
        """Crea el texto con su esquina en (vx, vy) del monitor; `box` = ancho y alto del recuadro (párrafo)."""
        proj = self.c.project
        x, y = self.to_proj(QPointF(vx, vy))
        x = min(max(0.0, x), proj.width - 8.0)
        y = min(max(0.0, y), proj.height - 8.0)
        _, k = self._k()
        size = default_size(proj)
        width = 0.0
        if box is not None:
            bw, bh = box[0] / k, box[1] / k
            size = int(max(12, min(size, bh * 0.8)))         # un recuadro bajo da letra más pequeña
            width = bw
        cid, t0 = new_id(), self.c.playhead
        self._token = self.c.begin_drag()
        self._edit = {"id": cid, "new": True, "width": width, "t0": t0, "x": x, "y": y, "size": size, "old": ""}
        self._apply("")
        self.c.select([cid])
        self._open_editor("")
        return cid

    def edit(self, clip_id: str) -> None:
        clip = self.c.project.clip(clip_id)
        if clip is None or clip.kind != "text":
            return
        if self._edit is not None:
            self.finish()
        self._token = self.c.begin_drag()
        self._edit = {"id": clip_id, "new": False, "width": 0.0, "old": clip.text}
        self._apply("")                                   # el render deja de dibujarlo: se ve el del editor
        self.c.select([clip_id])
        self._open_editor(clip.text)

    def _apply(self, text: str) -> None:
        ed = self._edit

        def run(p: Project) -> None:
            if ed["new"]:
                place_text(p, ed["id"], ed["t0"], ed["x"], ed["y"], ed["size"])
            clip = p.clip(ed["id"])
            if clip is not None:
                clip.text = text
        self.c.apply_drag(self._token, run)

    def _open_editor(self, text: str) -> None:
        ed = self.editor
        ed.wrap_on = self._edit["width"] > 0
        ed.setWordWrapMode(QTextOption.WrapMode.WordWrap if ed.wrap_on else QTextOption.WrapMode.NoWrap)
        ed.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth if ed.wrap_on else QPlainTextEdit.LineWrapMode.NoWrap)
        ed.blockSignals(True)
        ed.setPlainText(text)
        ed.blockSignals(False)
        self._place_editor()
        ed.show()
        ed.raise_()
        ed.setFocus()
        ed.moveCursor(ed.textCursor().MoveOperation.End)

    def _place_editor(self) -> None:
        e = self._edit
        clip = self.c.project.clip(e["id"])
        if clip is None:
            return
        _, k = self._k()
        tl = self.c.local_time(clip)
        size = clip.size * motion.value_at(clip, "scale", tl) / 100.0
        x, y, _, _ = text_rect(clip, self.c.project, tl, self.editor.toPlainText() or " ")
        ed = self.editor
        font = text_font(clip, size * k)
        color = QColor(clip.color) if QColor(clip.color).isValid() else QColor("white")
        bg = "rgba(0, 0, 0, 128)" if clip.box else "transparent"
        # La fuente va también en el estilo: el tema de la app fija la de los cuadros de texto y la pisaría.
        ed.setStyleSheet(f"QPlainTextEdit#InlineText {{ color: {color.name()}; background: {bg}; "
                         f"border: 1px dashed {self.accent.name()}; padding: 0px; "
                         f"font-family: '{font.family()}'; font-size: {font.pixelSize()}px; "
                         f"font-weight: {'bold' if font.bold() else 'normal'}; "
                         f"font-style: {'italic' if font.italic() else 'normal'}; }}")
        ed.setFont(font)
        pos = self.to_view(x, y)
        fm = QFontMetricsF(ed.font())
        ed.min_w = int(fm.averageCharWidth() * 4 + 8)
        w = int(e["width"] * k) if e["width"] > 0 else ed.min_w
        ed.setGeometry(int(pos.x()) - 3, int(pos.y()) - 3, max(ed.min_w, w), int(fm.height()) + 8)
        ed._grow()

    def finish(self) -> None:
        """Termina de escribir: el texto queda en el clip (un solo paso de deshacer). Vacío = nada que guardar."""
        e, token = self._edit, self._token
        if e is None or token is None:
            return
        self._edit, self._token = None, None
        text = self.editor.toPlainText().rstrip()
        self.editor.hide()
        if not text.strip():
            self.c.cancel_drag(token)                    # vacío: el texto nuevo no se crea; el de antes se queda
            if not e["new"]:
                self.c.select([e["id"]])
            return
        if e["width"] > 0:
            clip = self.c.project.clip(e["id"])
            if clip is not None:
                text = wrap(clip, text, clip.size, e["width"])
        self._edit, self._token = e, token
        self._apply(text)
        self._edit, self._token = None, None
        self.c.end_drag(token, "Texto")
        self.c.select([e["id"]])

    @property
    def editing(self) -> bool:
        return self._edit is not None
