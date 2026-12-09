"""Herramientas del clip (Qt): una pestaña del módulo de Propiedades con una tarjeta por herramienta grande.

Cada tarjeta funciona como el inspector de un editor profesional: dice qué hace la herramienta, en qué estado está el
clip («sin máscara», «con seguimiento»…), tiene el botón que la pone en marcha y, debajo, SUS controles:
  * Scratching Cat y Croma muestran los ajustes reales de su efecto (los mismos que en Controles de efectos, editan el
    mismo efecto y cada cambio es un paso de deshacer).
  * Estabilizar: modo Fijo (el punto queda clavado) o Suave (solo quita el temblor), cuánto suavizar y si se amplía
    la imagen para ocultar los bordes. Cambiar esto exige volver a analizar, como en cualquier estabilizador.
  * Reencuadre: el ritmo de la cámara virtual (tranquila, normal, ágil).
Propiedades se queda solo con los ajustes del clip (movimiento, opacidad, volumen…)."""
from __future__ import annotations

import os
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

from pyedit import effects, motion, scratch
from pyedit.effects import Param
from pyedit.reframe import PACE_NAMES

from . import fx_logic as fl
from .controller import Controller
from .fx_controls import FxCard
from .param_widgets import SliderParam

Action = Callable[[], None]
Button = Tuple[str, str, Action]                      # (texto, explicación corta, acción)

STAB_SMOOTH = Param("stab_smooth", "Suavizado", 1.0, 0.2, 4.0, 0.1, unit=" s")
VISUAL = ("video", "image")


def _seg(text: str, tip: str) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("SegButton")
    b.setCheckable(True)
    b.setToolTip(tip)
    return b


def _action(text: str, tip: str, action: Action, primary: bool = False) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("PanelPrimary" if primary else "PanelAction")
    b.setToolTip(tip)
    b.setMinimumWidth(60)
    b.clicked.connect(lambda checked=False: action())
    return b


class ToolCard(QFrame):
    """Tarjeta de una herramienta: título + estado, explicación corta, botones y controles."""

    def __init__(self, title: str, about: str, kinds: Sequence[str]):
        super().__init__()
        self.setObjectName("FxGroup")
        self.kinds = tuple(kinds)                     # tipos de clip con los que tiene sentido
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(12, 10, 12, 12)
        self.box.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = QLabel(title)
        self.title.setObjectName("CardHead")
        self.state = QLabel("")
        self.state.setObjectName("ToolState")
        self.state.hide()                             # solo las herramientas con estado lo muestran
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(self.state)
        self.box.addLayout(head)
        self.about = QLabel(about)
        self.about.setObjectName("Hint")
        self.about.setWordWrap(True)
        self.box.addWidget(self.about)
        self.grid: Optional[QGridLayout] = None
        self.buttons: List[QPushButton] = []

    def set_state(self, text: str, on: bool = False) -> None:
        self.state.setText(text)
        self.state.setVisible(bool(text))
        self.state.setProperty("on", "true" if on else "false")
        self.state.style().unpolish(self.state)
        self.state.style().polish(self.state)

    def add_buttons(self, buttons: Sequence[QPushButton]) -> None:
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(6)
        self.grid.setVerticalSpacing(6)
        self.buttons = list(buttons)
        self.box.addLayout(self.grid)

    def arrange(self, cols: int) -> None:
        if self.grid is None:
            return
        for b in self.buttons:
            self.grid.removeWidget(b)
        for i, b in enumerate(self.buttons):
            self.grid.addWidget(b, i // cols, i % cols)
        for k in range(2):
            self.grid.setColumnStretch(k, 1 if k < cols else 0)


class EffectSlot(QWidget):
    """Los controles de UN efecto del clip (p. ej. Scratching Cat), reconstruidos solo si el efecto cambia."""

    def __init__(self, fx_panel, type_: str):
        super().__init__()
        self.fx_panel, self.type = fx_panel, type_
        self.card: Optional[FxCard] = None
        self._sig = None
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)

    def entry(self, clip) -> Optional[dict]:
        return fl.find_entry(clip, type_=self.type) if clip is not None else None

    def load(self, clip) -> Optional[dict]:
        e = self.entry(clip)
        sig = (clip.id, e["id"], bool(e.get("on", True))) if e is not None else None
        if sig != self._sig:
            self._sig = sig
            if self.card is not None:
                self.lay.removeWidget(self.card)
                self.card.setParent(None)
                self.card.deleteLater()
                self.card = None
            if e is not None:
                defn = effects.get(self.type)
                self.card = FxCard(self.fx_panel, clip.id, e, defn, 0, 1)
                for b in self.card.findChildren(QToolButton):    # un solo efecto aquí: subir/bajar no aplica
                    if b.toolTip().startswith(("Subir", "Bajar")):
                        b.hide()
                self.lay.addWidget(self.card)
        elif self.card is not None and e is not None:
            self.card.update_values(e)
        self.setVisible(self.card is not None)
        return e


class ClipToolsPanel(QWidget):
    COLUMNS_FROM = 330                 # desde este ancho los botones van en dos columnas

    def __init__(self, controller: Controller, fx_panel, actions: Dict[str, Action], settings,
                 track_ai: QCheckBox, parent=None):
        super().__init__(parent)
        self.c, self.settings, self.a = controller, settings, actions
        self.cards: List[ToolCard] = []
        self._cols = 0
        self._scratch_jobs: Dict[str, Optional[scratch.Job]] = {}    # máscara -> su análisis (cuánto cubre del clip)
        self.hint = QLabel("Selecciona un clip en la secuencia para usar estas herramientas.")
        self.hint.setObjectName("Hint")
        self.hint.setWordWrap(True)
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 8)
        root.setSpacing(8)
        root.addWidget(self.hint)

        # --- Scratching Cat ---------------------------------------------------------------------
        self.scratch = self._card("Scratching Cat", "Aísla a una persona u objeto: píntalo en el monitor de Programa "
                                  "(trazos de Añadir y Quitar), analiza, y el fondo de este clip se vuelve transparente. "
                                  "Para poner textos detrás del sujeto, duplica el clip en la pista de abajo (sin "
                                  "Scratching Cat: hace de fondo) y pon los textos en una pista entre los dos.", VISUAL)
        self.btn_scratch = _action("Pintar el sujeto", "Abre los pinceles de Scratching Cat sobre el monitor de "
                                   "Programa", actions["scratch"], primary=True)
        self.scratch.add_buttons([self.btn_scratch])
        self.scratch_fx = EffectSlot(fx_panel, "scratching_cat")
        self.scratch.box.addWidget(self.scratch_fx)

        # --- Croma ------------------------------------------------------------------------------
        self.chroma = self._card("Croma", "Quita un color de fondo (pantalla verde o azul). Elige el color con el "
                                 "gotero y ajusta con «Ver: máscara» hasta que el fondo sea negro y el sujeto blanco.",
                                 VISUAL)
        self.btn_chroma = _action("Elegir el color (gotero)", "Haz clic en el fondo en el monitor de Programa",
                                  actions["eyedropper"], primary=True)
        self.chroma.add_buttons([self.btn_chroma])
        self.chroma_fx = EffectSlot(fx_panel, "chroma_key")
        self.chroma.box.addWidget(self.chroma_fx)

        # --- Seguir un objeto -------------------------------------------------------------------
        self.follow = self._card("Seguir un objeto", "1) Selecciona el video y marca el objeto (la mano, una cara…): "
                                 "se analiza una vez y queda guardado. 2) Selecciona uno o varios textos o clips y "
                                 "vincúlalos: se mueven con el objeto.", VISUAL + ("text",))
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel("Seguimiento"))
        self.track_combo = QComboBox()
        self.track_combo.setToolTip("Los seguimientos guardados en los videos del proyecto")
        self.track_combo.setMinimumWidth(80)
        row.addWidget(self.track_combo, 1)
        self.follow.box.addLayout(row)
        self._tracks_sig = None
        self.btn_mark = _action("Marcar un objeto", "Dibuja un recuadro ajustado al objeto en el monitor de Programa. "
                                "Con un texto seleccionado, sigue al video de debajo y lo pega directamente",
                                actions["track"], primary=True)
        self.btn_link = _action("Vincular al seguimiento", "Los clips seleccionados se mueven con el objeto, desde "
                                "donde están ahora", self._link)
        self.btn_unfollow = _action("Quitar el movimiento", "Borra los keyframes de posición y escala de este clip",
                                    self._clear_motion)
        self.follow.add_buttons([self.btn_mark, self.btn_link, self.btn_unfollow])
        self.follow.box.addWidget(track_ai)

        # --- Estabilizar ------------------------------------------------------------------------
        self.stab = self._card("Estabilizar", "Sigue un punto quieto de la escena (una esquina, un cartel) y aplica "
                               "el movimiento contrario. Al cambiar estos ajustes, vuelve a analizar.", ("video",))
        mode_row = QHBoxLayout()
        mode_row.setSpacing(4)
        mode_row.addWidget(QLabel("Modo"))
        self.btn_locked = _seg("Fijo", "La cámara queda clavada, como en un trípode")
        self.btn_smooth = _seg("Suave", "Solo quita el temblor; los paneos lentos se conservan")
        grp = QButtonGroup(self)
        for b in (self.btn_locked, self.btn_smooth):
            grp.addButton(b)
            mode_row.addWidget(b)
        mode_row.addStretch(1)
        self.stab.box.addLayout(mode_row)
        self.smooth = SliderParam(STAB_SMOOTH)
        self.smooth.setToolTip("Cuántos segundos de movimiento se promedian: más = cámara más tranquila")
        self.stab.box.addWidget(self.smooth)
        self.crop = QCheckBox("Ampliar para ocultar los bordes")
        self.crop.setToolTip("Al mover la imagen para compensar aparecen bordes vacíos: amplía lo justo para "
                             "taparlos (como mucho un 60 %)")
        self.stab.box.addWidget(self.crop)
        self.stab.add_buttons([_action("Analizar y estabilizar", "Dibuja un recuadro sobre un punto quieto de la "
                                       "escena", actions["stabilize"], primary=True), self.btn_unfollow_stab()])
        smooth_s = float(settings.get("stab_smooth", 0.0) or 0.0)
        (self.btn_smooth if smooth_s > 0 else self.btn_locked).setChecked(True)
        self.smooth.set_value(smooth_s if smooth_s > 0 else STAB_SMOOTH.default)
        self.crop.setChecked(bool(settings.get("stab_crop", True)))
        self.btn_smooth.toggled.connect(lambda _on: self._save_stab())
        self.smooth.committed.connect(lambda _v: self._save_stab())
        self.smooth.released.connect(self._save_stab)
        self.smooth.reset.connect(lambda: (self.smooth.set_value(STAB_SMOOTH.default), self._save_stab()))
        self.crop.toggled.connect(lambda _on: self._save_stab())

        # --- Reencuadre -------------------------------------------------------------------------
        self.reframe = self._card("Reencuadre", "Para secuencias verticales: Cat AI encuentra a las personas y una "
                                  "cámara virtual las sigue con planos fijos, paneos suaves y cortes.", VISUAL)
        pace_row = QHBoxLayout()
        pace_row.setSpacing(4)
        pace_row.addWidget(QLabel("Ritmo"))
        self.pace: Dict[str, QPushButton] = {}
        tips = {"calm": "Pocos cambios de plano, más largos", "normal": "Equilibrado",
                "lively": "Reacciona antes y corta más a menudo"}
        pgrp = QButtonGroup(self)
        for key, label in PACE_NAMES:
            b = _seg(label, tips[key])
            pgrp.addButton(b)
            pace_row.addWidget(b)
            self.pace[key] = b
            b.toggled.connect(lambda on, k=key: on and self._set("reframe_pace", k))
        pace_row.addStretch(1)
        self.pace.get(str(settings.get("reframe_pace", "normal")), self.pace["normal"]).setChecked(True)
        self.reframe.box.addLayout(pace_row)
        self.reframe.add_buttons([
            _action("Reencuadrar", "Analiza el clip y crea los keyframes de la cámara virtual", actions["reframe"],
                    primary=True),
            _action("Rellenar el cuadro", "Sin bandas negras: escala el clip hasta llenar el cuadro", actions["fill"])])

        # --- Tiempo y más -----------------------------------------------------------------------
        self.time = self._card("Tiempo", "Cambia la velocidad del clip o congela un fotograma.",
                               VISUAL + ("audio",))
        self.time.add_buttons([
            _action("Velocidad / duración", "Cámara lenta, rápida o al revés (Ctrl+R)", actions["speed"]),
            _action("Congelar fotograma", "Añade una imagen fija del cabezal (Ctrl+Mayús+F)", actions["freeze"])])
        self.more = self._card("Más", "Color, texto automático y limpieza del clip.", ())
        self.more.add_buttons([
            _action("Cat Color", "Corregir el color del clip", actions["color"]),
            _action("Subtítulos automáticos", "Cat AI escucha y escribe los subtítulos (Ctrl+Mayús+T)",
                    actions["subtitles"]),
            _action("Animar texto (pop)", "Subtítulos que aparecen palabra a palabra", actions["easycap"]),
            _action("Quitar efectos", "Quita todos los efectos del clip", actions["clear_fx"]),
            _action("Quitar transiciones", "Quita las transiciones del clip", actions["clear_trans"]),
            _action("Activar / desactivar", "Apaga el clip sin borrarlo (Mayús+E)", actions["toggle"])])
        for card in self.cards:
            root.addWidget(card)
        root.addStretch(1)
        self._arrange(2)
        controller.subscribe(self._on_event)
        self.refresh()

    # ---- construcción ----------------------------------------------------------------------------

    def _card(self, title: str, about: str, kinds: Sequence[str]) -> ToolCard:
        card = ToolCard(title, about, kinds)
        self.cards.append(card)
        return card

    def btn_unfollow_stab(self) -> QPushButton:
        self.btn_unstab = _action("Quitar la estabilización", "Borra los keyframes de posición y escala del clip",
                                  self._clear_motion)
        return self.btn_unstab

    def _arrange(self, cols: int) -> None:
        if cols == self._cols:
            return
        self._cols = cols
        for card in self.cards:
            card.arrange(cols)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange(2 if event.size().width() >= self.COLUMNS_FROM else 1)

    # ---- ajustes ----------------------------------------------------------------------------------

    def _set(self, key: str, value) -> None:
        self.settings.set(key, value)
        self.settings.save()

    def _save_stab(self) -> None:
        smooth = self.btn_smooth.isChecked()
        self.smooth.setEnabled(smooth)
        self.settings.set("stab_smooth", round(float(self.smooth.field.value()), 2) if smooth else 0.0)
        self.settings.set("stab_crop", self.crop.isChecked())
        self.settings.save()

    def stab_settings(self) -> Tuple[float, bool]:
        return float(self.settings.get("stab_smooth", 0.0) or 0.0), bool(self.settings.get("stab_crop", True))

    # ---- acciones propias -------------------------------------------------------------------------

    def _link(self) -> None:
        data = self.track_combo.currentData()
        if data:
            self.a["link"](list(self.c.selection), data[0], data[1])

    def _refresh_tracks(self, clip) -> None:
        from .track_overlay import project_tracks
        found = project_tracks(self.c.project)
        sig = tuple((c.id, tr.get("id"), tr.get("name")) for c, tr in found)
        if sig != self._tracks_sig:
            self._tracks_sig = sig
            keep = self.track_combo.currentData()
            self.track_combo.clear()
            for c, tr in found:
                n = len(tr.get("data", {}).get("f", ()))
                self.track_combo.addItem(f"{tr.get('name')} · {c.name or os.path.basename(c.path)} · {n} fotogramas",
                                         (c.id, tr.get("id")))
            if not found:
                self.track_combo.addItem("Ninguno todavía: marca un objeto", None)
            idx = self.track_combo.findData(keep) if keep else -1
            if idx < 0 and clip is not None:                   # por defecto, el del video seleccionado
                idx = next((i for i, (c, _tr) in enumerate(found) if c.id == clip.id), -1)
            self.track_combo.setCurrentIndex(max(0, idx if idx >= 0 else len(found) - 1))
        self.track_combo.setEnabled(bool(found))
        targets = [cid for cid in self.c.selection if (x := self.c.project.clip(cid)) is not None
                   and x.kind in ("video", "image", "text")]
        data = self.track_combo.currentData()
        self.btn_link.setEnabled(bool(found) and bool(targets) and not (len(targets) == 1 and data
                                                                       and targets[0] == data[0]))

    def _clear_motion(self) -> None:
        clip = self.c.inspected_clip()
        if clip is None:
            return
        cid = clip.id

        def op(project) -> None:
            c = project.clip(cid)
            for prop in ("pos_x", "pos_y", "scale"):
                if motion.is_animated(c, prop):
                    motion.reset_prop(c, prop)

        self.c.edit_motion(op)

    # ---- estado -----------------------------------------------------------------------------------

    def _on_event(self, event: str) -> None:
        if event in ("selection", "project"):
            self.refresh()

    def _scratch_coverage(self, clip, matte: str) -> Optional[Tuple[int, int]]:
        """(fotogramas con máscara, fotogramas del clip) del análisis de esa máscara; None si no se sabe. Cada análisis
        guarda una máscara con nombre nuevo, así que se lee una sola vez por máscara."""
        if matte not in self._scratch_jobs:
            try:
                self._scratch_jobs[matte] = scratch.Job.load(os.path.dirname(matte))
            except Exception:                                        # noqa: BLE001 - es solo un aviso
                self._scratch_jobs[matte] = None
        job = self._scratch_jobs[matte]
        if job is None or job.fps <= 0:
            return None
        first, last = scratch.clip_range(clip.src_in, clip.src_out, job.fps)
        return scratch.coverage(job, first, last), last - first + 1

    def refresh(self) -> None:
        clip = self.c.inspected_clip()
        self.hint.setVisible(clip is None)
        kind = clip.kind if clip is not None else ""
        shown = {}
        for card in self.cards:
            shown[card] = clip is not None and (not card.kinds or kind in card.kinds)
            card.setVisible(shown[card])
        self.smooth.setEnabled(self.btn_smooth.isChecked())
        if clip is None:
            return
        if shown[self.scratch]:
            e = self.scratch_fx.load(clip)
            matte = str(effects.resolved(e).get("matte") or "") if e is not None else ""
            ready = bool(matte)
            state = "Máscara lista" if ready else "Sin máscara"
            part = self._scratch_coverage(clip, matte) if ready else None
            if part is not None and part[0] < part[1]:
                state = f"Máscara parcial ({part[0]}/{part[1]})"     # el resto del clip se ve entero
            self.scratch.set_state(state, ready)
            self.btn_scratch.setText("Editar la máscara" if ready else "Pintar el sujeto")
        if shown[self.chroma]:
            e = self.chroma_fx.load(clip)
            self.chroma.set_state("Aplicado" if e is not None else "Sin croma", e is not None)
            self.btn_chroma.setText("Cambiar el color (gotero)" if e is not None else "Elegir el color (gotero)")
        self._refresh_tracks(clip)
        moving = motion.is_animated(clip, "pos_x") or motion.is_animated(clip, "pos_y")
        n = len(motion.keys(clip, "pos_x"))
        self.follow.set_state(f"En movimiento · {n} keyframes" if moving else "Quieto", moving)
        self.btn_unfollow.setEnabled(moving)
        self.btn_unstab.setEnabled(moving)
        self.stab.set_state("Con keyframes" if moving else "Sin estabilizar", moving)


def track_ai_box(checked: bool, on_toggle: Callable[[bool], None]) -> QCheckBox:
    box = QCheckBox("Seguir con Cat AI (más fiable, más lento)")
    box.setToolTip("Cat AI vigila que el seguimiento no se salga del objeto (cambios de forma, acercamientos, giros). "
                   "Sin él, el seguimiento clásico es mucho más rápido.")
    box.setChecked(checked)
    box.toggled.connect(on_toggle)
    return box
