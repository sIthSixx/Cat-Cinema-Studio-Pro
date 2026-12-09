"""Panel Texto (Qt): los textos y subtítulos de la secuencia en una tabla; aquí se importa y se exporta el .srt."""
from __future__ import annotations

from typing import List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QMenu, QMessageBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from pyedit import EditorError, srt

from . import text_logic as tl
from .controller import Controller

ID_ROLE = Qt.ItemDataRole.UserRole


class TextPanel(QWidget):
    status = Signal(str)

    def __init__(self, controller: Controller, parent=None):
        super().__init__(parent)
        self.c = controller
        self._building = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)
        row = QHBoxLayout()
        self.btn_add = QPushButton("Añadir")
        self.btn_add.setToolTip("Nuevo texto en el cabezal")
        # importar y exportar van juntos en un botón con menú: cuatro botones largos no caben en un panel estrecho
        self.btn_subs = QPushButton("Subtítulos ▾")
        self.btn_subs.setToolTip("Importar o exportar subtítulos (.srt / .vtt)")
        subs = QMenu(self.btn_subs)
        self.act_import = subs.addAction("Importar .srt / .vtt…")
        self.act_import.setToolTip("Convierte un archivo .srt o .vtt en textos de la pista V3")
        self.act_export = subs.addAction("Exportar .srt / .vtt…")
        self.act_export.setToolTip("Guarda los textos de la secuencia como archivo .srt o .vtt")
        self.btn_subs.setMenu(subs)
        self.btn_delete = QPushButton("Eliminar")
        for b in (self.btn_add, self.btn_subs, self.btn_delete):
            b.setMinimumWidth(b.sizeHint().width())
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.lbl = QLabel("")
        self.lbl.setObjectName("Hint")
        self.lbl.setWordWrap(True)
        lay.addWidget(self.lbl)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Inicio", "Fin", "Texto"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table, 1)

        self.btn_add.clicked.connect(lambda checked=False: self.add_text())
        self.act_import.triggered.connect(lambda checked=False: self.import_srt())
        self.act_export.triggered.connect(lambda checked=False: self.export_srt())
        self.btn_delete.clicked.connect(lambda checked=False: self.delete_selected())
        self.table.itemChanged.connect(self._edited)
        self.table.cellClicked.connect(self._clicked)
        controller.subscribe(self._on_event)
        self.refresh()

    # ---- datos -------------------------------------------------------------------------------------

    def _on_event(self, event: str) -> None:
        if event in ("project", "title", "selection"):
            self.refresh()

    def refresh(self) -> None:
        rows = tl.cues(self.c.project)
        self._building = True
        try:
            self.table.setRowCount(len(rows))
            selected = set(self.c.selection)
            for r, (cid, start, end, text) in enumerate(rows):
                for col, value in enumerate((tl.clock(start), tl.clock(end), text.replace("\n", " ⏎ "))):
                    item = QTableWidgetItem(value)
                    item.setData(ID_ROLE, cid)
                    if col < 2:
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.table.setItem(r, col, item)
                if cid in selected:
                    self.table.selectRow(r)
            self.lbl.setText(tl.summary(self.c.project))
        finally:
            self._building = False

    def _clicked(self, row: int, col: int) -> None:
        item = self.table.item(row, 0)
        if item is None:
            return
        cid = item.data(ID_ROLE)
        clip = self.c.project.clip(cid)
        if clip is not None:
            self.c.select([cid])
            self.c.set_playhead(clip.start)

    def _edited(self, item: QTableWidgetItem) -> None:
        if self._building or item.column() != 2:
            return
        cid = item.data(ID_ROLE)
        text = item.text().replace(" ⏎ ", "\n")
        if self.c.project.clip(cid) is None or not text.strip():
            self.refresh()
            return
        self.c.set_props(cid, text=text, name=text.split("\n")[0][:28])

    # ---- acciones ----------------------------------------------------------------------------------

    def add_text(self) -> None:
        self.c.add_text()
        self.status.emit("Texto añadido en el cabezal. Escribe el contenido en la tabla (doble clic).")

    def delete_selected(self) -> None:
        ids: List[str] = sorted({self.table.item(i.row(), 0).data(ID_ROLE) for i in self.table.selectedIndexes()
                                 if self.table.item(i.row(), 0) is not None})
        if not ids:
            return
        self.c.select(ids)
        self.c.delete_selection()

    def import_srt(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Importar subtítulos", "", "Subtítulos (*.srt *.vtt)")
        if not path:
            return
        try:
            count = self.c.import_srt(path)
        except EditorError as exc:
            QMessageBox.warning(self, "Cat Cinema Studio Pro", str(exc))
            return
        self.status.emit(f"Se añadieron {count} subtítulos como textos en la pista V3.")

    def export_srt(self) -> None:
        rows = tl.cues(self.c.project)
        if not rows:
            QMessageBox.information(self, "Cat Cinema Studio Pro", "No hay textos en la secuencia para exportar.")
            return
        path, selected = QFileDialog.getSaveFileName(self, "Exportar subtítulos", "subtitulos.srt", "SubRip (*.srt);;WebVTT (*.vtt)")
        if not path:
            return
        if not path.lower().endswith((".srt", ".vtt")):
            path += ".vtt" if "WebVTT" in selected else ".srt"
        try:
            n = srt.save_subtitles(path, [(s, e, t) for _, s, e, t in rows])
        except OSError as exc:
            QMessageBox.warning(self, "Cat Cinema Studio Pro", f"No pude guardar el archivo: {exc}")
            return
        self.status.emit(f"{n} subtítulos guardados en {path}.")
