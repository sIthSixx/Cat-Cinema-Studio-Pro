"""
Efectos del clip dentro de «Controles de efectos» (Qt): la pila de efectos de video y la de audio.

Cada efecto es una tarjeta: casilla de activar (fx), nombre, subir/bajar, restablecer y quitar; debajo sus parámetros con
deslizadores. Todo pasa por FxEditor (un paso de deshacer por ajuste) y el render usa exactamente los mismos valores.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton, QVBoxLayout,
                               QWidget)

from pyedit import catcolor, effects, transitions

from . import fx_logic as fl
from .controller import Controller
from .icons import apply_icon
from .param_widgets import ColorParam, ParamWidget, make_param_widget
from .scrub_field import ScrubField


def _tool(icon: str, glyph: str, tip: str, size: int = 14) -> QToolButton:
    b = QToolButton()
    b.setObjectName("Tool")
    b.setToolTip(tip)
    apply_icon(b, icon, glyph, size)
    return b


class FxCard(QFrame):
    def __init__(self, panel: "FxControls", clip_id: str, entry: dict, defn: effects.EffectDef, index: int, count: int):
        super().__init__()
        self.panel, self.clip_id, self.fx_id, self.defn = panel, clip_id, entry["id"], defn
        self.setObjectName("FxCard")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.widgets: Dict[str, ParamWidget] = {}
        self._token: Optional[str] = None

        self.on = QCheckBox("")
        self.on.setToolTip("Activar o desactivar este efecto (el video se renderiza con o sin él)")
        self.on.setChecked(bool(entry.get("on", True)))
        self.on.toggled.connect(lambda v: panel.editor.toggle(self.clip_id, self.fx_id, bool(v)))
        title = QLabel(f"<b>{defn.label}</b>")
        up = _tool("up", "▲", "Subir (se aplica antes)")
        down = _tool("up", "▼", "Bajar (se aplica después)")
        up.setEnabled(index > 0)
        down.setEnabled(index < count - 1)
        down.setStyleSheet("")
        reset = _tool("reset", "↺", "Restablecer todos los valores de este efecto")
        remove = _tool("close", "✕", "Quitar este efecto del clip")
        up.clicked.connect(lambda checked=False: panel.editor.move(self.clip_id, self.fx_id, index - 1))
        down.clicked.connect(lambda checked=False: panel.editor.move(self.clip_id, self.fx_id, index + 1))
        reset.clicked.connect(lambda checked=False: panel.editor.reset(self.clip_id, self.fx_id))
        remove.clicked.connect(lambda checked=False: panel.editor.remove(self.clip_id, self.fx_id))
        head = QHBoxLayout()
        head.setContentsMargins(4, 2, 4, 2)
        for w in (self.on, title):
            head.addWidget(w)
        head.addStretch(1)
        for w in (up, down, reset, remove):
            head.addWidget(w)

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 4)
        root.setSpacing(1)
        root.addLayout(head)

        if defn.type == "cat_color":
            self._build_cat_color(root, entry)
        else:
            for p in defn.params:
                w = make_param_widget(p, with_eyedropper=(defn.type == "chroma_key"))
                if w is None:
                    continue
                self.widgets[p.key] = w
                self._wire(w, p.key)
                if isinstance(w, ColorParam) and defn.type == "chroma_key":
                    w.eyedropper.connect(lambda: panel.eyedropper.emit(self.clip_id, self.fx_id))
                root.addWidget(w)
            if not defn.params:
                note = QLabel("Sin ajustes: se aplica tal cual.")
                note.setObjectName("Hint")
                root.addWidget(note)
        self.update_values(entry)

    def _build_cat_color(self, root: QVBoxLayout, entry: dict) -> None:
        self.look_label = QLabel("")
        self.look_label.setObjectName("Hint")
        self.look_label.setWordWrap(True)
        root.addWidget(self.look_label)
        mix = make_param_widget(self.defn.param("mix"))
        self.widgets["mix"] = mix
        self._wire(mix, "mix")
        root.addWidget(mix)
        btn = QPushButton("Abrir en el módulo Cat Color…")
        btn.setToolTip("Básico, ruedas, curvas, HSL, creativo, viñeta y looks")
        btn.clicked.connect(lambda checked=False: self.panel.open_color.emit())
        root.addWidget(btn)

    def _wire(self, w: ParamWidget, key: str) -> None:
        ed = self.panel.editor
        w.pressed.connect(lambda: setattr(self, "_token", ed.begin()))
        w.live.connect(lambda v, k=key: self._token is not None and ed.live(self._token, self.clip_id, self.fx_id, k, v))
        w.released.connect(self._release)
        w.committed.connect(lambda v, k=key: ed.set(self.clip_id, self.fx_id, k, v))
        w.reset.connect(lambda k=key: ed.reset(self.clip_id, self.fx_id, k))

    def _release(self) -> None:
        token, self._token = self._token, None
        if token is not None:
            self.panel.editor.end(token)

    def update_values(self, entry: dict) -> None:
        values = effects.resolved(entry)
        for key, w in self.widgets.items():
            w.set_value(values[key])
        if self.defn.type == "cat_color":
            look = entry.get("look")
            n = sum(1 for p in catcolor.PARAMS if p.key != "mix" and values[p.key] != p.default)
            self.look_label.setText(f"Look: {look}" if look else (f"{n} ajuste(s) hechos en Cat Color" if n else "Sin ajustes todavía."))
        self.on.blockSignals(True)
        self.on.setChecked(bool(entry.get("on", True)))
        self.on.blockSignals(False)


class FxSection(QWidget):
    def __init__(self, panel: "FxControls", title: str, media: str):
        super().__init__()
        self.panel, self.media = panel, media
        self.clip_id: Optional[str] = None
        self.cards: List[FxCard] = []
        self.title = QLabel(title)
        self.title.setStyleSheet("font-weight: bold; padding-top: 8px;")
        self.add = _tool("plus", "＋", "Añadir un efecto", 16)
        self.add.clicked.connect(lambda checked=False: self._add_menu())
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.addWidget(self.title, 1)
        head.addWidget(self.add)
        self.empty = QLabel("Sin efectos. Usa ＋ o el panel Efectos (doble clic o arrastra).")
        self.empty.setObjectName("Hint")
        self.empty.setWordWrap(True)
        self.box = QVBoxLayout()
        self.box.setSpacing(4)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addLayout(head)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        root.addWidget(line)
        root.addWidget(self.empty)
        root.addLayout(self.box)

    def _add_menu(self) -> None:
        if self.clip_id is None:
            return
        menu = QMenu(self)
        for cat, defs in effects.categories(self.media):
            sub = menu.addMenu(cat)
            for d in defs:
                if effects.usable(d):
                    sub.addAction(d.label).triggered.connect(
                        lambda checked=False, t=d.type: self.panel.editor.add(self.clip_id, t))
        menu.exec(self.add.mapToGlobal(self.add.rect().bottomLeft()))

    def rebuild(self, clip) -> None:
        for card in self.cards:
            self.box.removeWidget(card)
            card.setParent(None)
            card.deleteLater()
        self.cards = []
        self.clip_id = clip.id if clip is not None else None
        entries = [(e, effects.get(e["type"])) for e in (clip.effects if clip is not None else [])]
        entries = [(e, d) for e, d in entries if d is not None]
        self.empty.setVisible(not entries)
        for i, (e, d) in enumerate(entries):
            card = FxCard(self.panel, clip.id, e, d, i, len(entries))
            self.cards.append(card)
            self.box.addWidget(card)

    def update_values(self, clip) -> None:
        by_id = {e["id"]: e for e in clip.effects}
        for card in self.cards:
            if card.fx_id in by_id:
                card.update_values(by_id[card.fx_id])


class TransitionBox(QWidget):
    """Transiciones de entrada y de salida del clip seleccionado (tipo y duración)."""

    def __init__(self, panel: "FxControls"):
        super().__init__()
        self.panel = panel
        self.clip_id: Optional[str] = None
        self._busy = False
        title = QLabel("Transiciones")
        title.setStyleSheet("font-weight: bold; padding-top: 8px;")
        self.rows = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(title)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        root.addWidget(line)
        for side, text in (("in", "Entrada"), ("out", "Salida")):
            combo = QComboBox()
            combo.addItem("Ninguna", "")
            for key, label, tip in transitions.TRANSITIONS:
                combo.addItem(label, key)
            spin = ScrubField(decimals=2)
            spin.setRange(transitions.MIN_DURATION, transitions.MAX_DURATION)
            spin.setSingleStep(0.1)
            spin.setSuffix(" s")
            spin.setValue(transitions.DEFAULT_DURATION)
            combo.currentIndexChanged.connect(lambda _i, s=side: self._changed(s))
            spin.valueChanged.connect(lambda _v, s=side: self._changed(s))
            row = QHBoxLayout()
            row.addWidget(QLabel(text))
            row.addWidget(combo, 1)
            row.addWidget(spin)
            root.addLayout(row)
            self.rows[side] = (combo, spin)
        hint = QLabel("Entre dos clips pegados forman una transición en el corte. Sin vecino, el clip aparece o desaparece sobre lo de abajo.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        root.addWidget(hint)

    def _entry(self, clip, side: str) -> dict:
        if side == "in":
            return transitions.clean(clip.trans_in)
        nxt = transitions.next_adjacent(self.panel.c.project.clips, clip)
        return transitions.clean(nxt.trans_in if nxt is not None else clip.trans_out)

    def load(self, clip) -> None:
        self.clip_id = clip.id if clip is not None else None
        if clip is None:
            return
        self._busy = True
        for side, (combo, spin) in self.rows.items():
            e = self._entry(clip, side)
            combo.setCurrentIndex(max(0, combo.findData(e.get("type", ""))))
            if e:
                spin.setValue(e["dur"])
        self._busy = False

    def _changed(self, side: str) -> None:
        if self._busy or self.clip_id is None:
            return
        combo, spin = self.rows[side]
        key = str(combo.currentData() or "")
        entry = self._entry(self.panel.c.project.clip(self.clip_id), side) if self.panel.c.project.clip(self.clip_id) else {}
        if entry.get("type", "") == key and (not key or abs(entry["dur"] - spin.value()) < 1e-6):
            return
        self.panel.c.set_transition([self.clip_id], side, key, spin.value())


class FxControls(QWidget):
    open_color = Signal()
    eyedropper = Signal(str, str)              # id del clip, id del efecto de croma que recibirá el color

    def __init__(self, controller: Controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self.editor = fl.FxEditor(controller)
        self._sig = None
        self.video = FxSection(self, "Efectos de video", "video")
        self.audio = FxSection(self, "Efectos de audio", "audio")
        self.trans = TransitionBox(self)
        self.hint = QLabel("Selecciona un clip en la secuencia para animar su movimiento, opacidad y volumen, y para ver sus efectos.")
        self.hint.setObjectName("Hint")
        self.hint.setWordWrap(True)
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 4, 8, 8)
        root.addWidget(self.hint)
        root.addWidget(self.video)
        root.addWidget(self.trans)
        root.addWidget(self.audio)
        controller.subscribe(self._on_event)
        self.refresh(force=True)

    def targets(self):
        """(clip de video/imagen, clip de audio) a los que se refieren las dos secciones."""
        clip = self.c.inspected_clip()
        if clip is None:
            return None, None
        if clip.kind in ("audio", "nest_audio"):
            return None, clip
        if clip.kind in ("video", "image", "nest", "adjust"):
            return clip, fl_audio(self.c, clip)
        return None, None

    def _on_event(self, event: str) -> None:
        if event in ("selection", "project"):
            self.refresh(force=False)

    def refresh(self, force: bool = False) -> None:
        v, a = self.targets()
        sig = (fl.effect_signature(v), fl.effect_signature(a))
        self.hint.setVisible(v is None and a is None)
        self.video.setVisible(v is not None)
        self.trans.setVisible(v is not None)
        self.trans.load(v)
        self.audio.setVisible(a is not None)
        if force or sig != self._sig:
            self._sig = sig
            self.video.rebuild(v)
            self.audio.rebuild(a)
        else:
            if v is not None:
                self.video.update_values(v)
            if a is not None:
                self.audio.update_values(a)

    def set_chroma_color(self, clip_id: str, fx_id: str, color: str) -> None:
        self.editor.set(clip_id, fx_id, "color", color)


def fl_audio(controller: Controller, clip) -> Optional[object]:
    from .controls_logic import linked_audio_of
    return linked_audio_of(controller.project, clip)
