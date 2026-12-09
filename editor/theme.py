"""Temas visuales de Cat Cinema Studio Pro: negro con morado amatista y rojo rosado, en tres fondos
(Black Cat Cinema, el predeterminado y la identidad del programa; Gris Profesional y OLED Absoluto). Solo texto/colores, sin importar Qt."""
from __future__ import annotations

import os
from typing import Dict

from .studio_state import THEMES

# Identidad: morado amatista como acento principal y rojo carmesí como segundo color (grabar, audio, avisos).
# Los dos se mezclan en degradado en los botones principales; nada de amarillo ni de azul.
_BRAND = dict(accent="#9b6bff", accent_hi="#a884ff", accent_lo="#6f45e0", on_accent="#ffffff",
              accent2="#e8233f", accent2_hi="#ff4057",
              soft="rgba(155, 107, 255, 38)", soft2="rgba(155, 107, 255, 70)", danger="#ff3b4e")

_PALETTES: Dict[str, Dict[str, str]] = {
    THEMES[0]: dict(bg="#0b0a10", panel="#121119", panel2="#17151f", field="#0e0d14",
                    border="#24212e", border2="#332f40", text="#e7e4ef", muted="#8f89a0",
                    btn="#1c1926", btn_hover="#262233", **_BRAND),
    THEMES[1]: dict(bg="#1a191d", panel="#222126", panel2="#29282e", field="#1a191e",
                    border="#36343c", border2="#48454f", text="#e2e0e6", muted="#a09ca8",
                    btn="#2f2d35", btn_hover="#3a3741", **_BRAND),
    THEMES[2]: dict(bg="#000000", panel="#09080c", panel2="#0f0e13", field="#000000",
                    border="#1d1b23", border2="#302d38", text="#e2e0e6", muted="#8b8794",
                    btn="#14121a", btn_hover="#1e1b26", **_BRAND),
}

_TEMPLATE = """
QMainWindow, QWidget, QDialog {
    background-color: @bg@;
    color: @text@;
    font-family: 'Segoe UI Variable Text', 'Segoe UI', 'Inter', -apple-system, sans-serif;
    font-size: 11px;
}
QLabel { background: transparent; }
QToolTip { background-color: @panel2@; color: @text@; border: 1px solid @border2@; border-radius: 6px; padding: 5px 8px; }

/* ---- menús: flotantes y redondeados ---- */
QMenuBar { background-color: @bg@; color: @muted@; border: none; padding: 3px 6px; }
QMenuBar::item { background: transparent; padding: 4px 10px; border-radius: 6px; }
QMenuBar::item:selected { background-color: @btn_hover@; color: #ffffff; }
QMenu { background-color: @panel2@; color: @text@; border: 1px solid @border2@; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 6px 24px 6px 22px; border-radius: 6px; }
QMenu::item:selected { background-color: @soft2@; color: #ffffff; }
QMenu::item:disabled { color: #5d586a; }
QMenu::separator { height: 1px; background: @border@; margin: 5px 8px; }
QMenu::indicator { width: 12px; height: 12px; left: 6px; }

/* ---- barra superior: marca | páginas al centro | Exportar a la derecha ---- */
QWidget#AppHeader { background-color: @bg@; border-bottom: 1px solid @border@; }
QWidget#AppHeader QWidget { background: transparent; }
QLabel#Brand { color: @text@; font-weight: 600; font-size: 13px; padding: 0 14px 0 2px; background: transparent; }
QPushButton#Workspace { background: transparent; border: 1px solid transparent; border-radius: 14px;
                        color: @muted@; padding: 5px 16px; font-size: 12px; }
QPushButton#Workspace:hover { color: @text@; background-color: @btn@; }
QPushButton#Workspace:checked { color: #ffffff; background-color: @soft@; border: 1px solid @soft2@; }
QWidget#AppHeader QPushButton#ExportButton {
    background-color: @btn@; border: 1px solid @border2@; color: @text@; font-weight: 600;
    padding: 5px 16px 5px 12px; border-radius: 14px; font-size: 12px; }
QWidget#AppHeader QPushButton#ExportButton:hover { background-color: @soft@; border-color: @accent@; color: #ffffff; }
QWidget#AppHeader QPushButton#ExportButton:pressed { background-color: @soft2@; }
QToolButton#WorkspaceMenu { background: transparent; border: 1px solid transparent; border-radius: 13px; color: @muted@; padding: 5px 10px; }
QToolButton#WorkspaceMenu:hover { color: @text@; background-color: @btn@; }
QToolButton#WorkspaceMenu::menu-indicator { image: none; width: 0px; }
QPushButton#UpdateButton { background-color: @soft@; border: 1px solid @soft2@; color: #ffffff;
                           border-radius: 13px; padding: 5px 14px; font-weight: 600; }
QPushButton#UpdateButton:hover { background-color: @soft2@; border-color: @accent@; }
QPushButton#UpdateButton:disabled { color: @text@; }
QPushButton#Accent {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 @accent@, stop:1 @accent2@);
    border: 1px solid rgba(255, 255, 255, 30); color: #ffffff; font-weight: 600; padding: 7px 20px; border-radius: 9px; }
QPushButton#Accent:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 @accent_hi@, stop:1 @accent2_hi@); }
QPushButton#Accent:disabled { background-color: @btn@; color: #5d586a; }

/* ---- paneles acoplables propios: tarjetas redondeadas que flotan sobre el fondo ---- */
QFrame#DockGroup { background-color: @panel@; border: 1px solid @border@; border-radius: 10px; }
QFrame#DockGroup[focused="true"] { border: 1px solid @soft2@; }
QWidget#DockHeader { background-color: @panel2@; border: none; border-bottom: 1px solid @border@;
                     border-top-left-radius: 10px; border-top-right-radius: 10px; }
QTabBar#DockTabBar { background: transparent; }
QTabBar#DockTabBar::tab { background: transparent; color: @muted@; padding: 4px 4px 4px 11px; margin: 5px 1px 5px 2px;
                          border: 1px solid transparent; border-radius: 8px; font-size: 11px; }
QTabBar#DockTabBar::tab:selected { color: #ffffff; background-color: @btn@; border-color: @border2@; }
QTabBar#DockTabBar[crowded="true"]::tab { padding: 4px 5px; margin: 5px 0px 5px 1px; }
QTabBar#DockTabBar::tab:hover:!selected { color: @text@; background-color: rgba(255, 255, 255, 8); }
QFrame#DockGroup[focused="true"] QTabBar#DockTabBar::tab:selected { background-color: @soft@; border-color: @soft2@; }
QToolButton#DockClose { background: transparent; border: none; color: @muted@; padding: 0 5px; font-size: 9px;
                        min-width: 14px; border-radius: 7px; }
QToolButton#DockClose:hover { color: #ffffff; background-color: @btn_hover@; }
QToolButton#DockMenu { background: transparent; border: none; color: @muted@; padding: 2px 8px; font-size: 14px; border-radius: 6px; }
QToolButton#DockMenu:hover { color: #ffffff; background-color: @btn_hover@; }
QToolButton#DockMenu::menu-indicator { image: none; width: 0px; }
QLabel#MonitorTitle { color: @text@; padding: 5px 10px; background-color: @panel2@; border-bottom: 1px solid @border@; }
QLabel#Timecode { color: @accent_hi@; font-family: 'Cascadia Mono', 'Consolas', 'Courier New', monospace;
                  font-size: 13px; font-weight: 600; }
QLineEdit#Timecode { color: @accent_hi@; font-family: 'Cascadia Mono', 'Consolas', 'Courier New', monospace;
                     font-size: 13px; font-weight: 600; background: transparent; border: 1px solid transparent;
                     border-radius: 6px; padding: 0px 3px; }
QLineEdit#Timecode:hover { border-color: @border2@; }
QLineEdit#Timecode:focus { background-color: @field@; border-color: @soft2@; }
QLabel#Hint { color: @muted@; }
QLabel#Muted { color: @muted@; }
QFrame#ToolsPanel { background-color: @panel@; border: 1px solid @border@; border-radius: 10px; }
QFrame#FxGroup { background-color: @panel2@; border: 1px solid @border@; border-radius: 10px; }
QWidget#EffectRow { background: transparent; border-radius: 8px; }
QWidget#EffectRow:hover { background-color: rgba(255, 255, 255, 8); }
QFrame#MixerStrip { background-color: @panel2@; border: 1px solid @border@; border-radius: 8px; }

/* ---- botones ---- */
QPushButton, QToolButton {
    background-color: @btn@; color: #f1eff5; border: 1px solid @border2@;
    border-radius: 7px; padding: 5px 12px;
}
QPushButton:hover, QToolButton:hover { background-color: @btn_hover@; border-color: @soft2@; }
QPushButton:pressed, QToolButton:pressed { background-color: @accent_lo@; border-color: @accent@; color: #ffffff; }
QToolButton:checked, QPushButton:checked { background-color: @accent@; border-color: @accent_hi@; color: @on_accent@; }
QToolButton#TlBar { padding: 2px 6px; border-radius: 6px; font-size: 11px; }
QToolButton#NestBack { padding: 2px 10px; border-radius: 9px; font-size: 11px; font-weight: bold; background-color: @accent_lo@; border-color: @accent@; color: #ffffff; }
QToolButton#NestBack:hover { background-color: @accent@; }
QLabel#NestPath { color: @accent_hi@; font-size: 11px; font-weight: bold; padding-left: 4px; }
QPushButton:default { border-color: @soft2@; }
QPushButton#MixerToggle { padding: 3px 0; font-weight: bold; border-radius: 6px; }
QPushButton#MixerToggle:checked { background-color: @accent2@; border-color: @accent2_hi@; }
QPushButton:disabled, QToolButton:disabled { color: #5d586a; border-color: @border@; background-color: @panel@; }
QPushButton::menu-indicator { subcontrol-position: right center; right: 8px; }
QPushButton#Transport { background: transparent; border: none; padding: 2px 5px; font-size: 12px; color: @text@; border-radius: 7px; }
QPushButton#Transport:hover { background-color: @btn_hover@; }
QPushButton#Transport:pressed { background-color: @soft2@; color: #ffffff; }
QPushButton#PlayButton {
    background-color: @btn@; border: 1px solid @border2@; font-size: 14px; color: @text@;
    min-width: 34px; max-width: 34px; min-height: 22px; max-height: 22px; padding: 0; border-radius: 7px; }
QPushButton#PlayButton:hover { background-color: @btn_hover@; border-color: @soft2@; }
QPushButton#PlayButton:pressed { background-color: @soft@; }
QFrame#ScratchBar { background-color: rgba(18, 17, 25, 235); border: 1px solid @soft2@; border-radius: 12px; }
QLabel#ScratchTitle { color: #ffffff; font-weight: 700; padding-right: 6px; }
QFrame#TransportBar { background-color: @panel2@; border: 1px solid @border@; border-radius: 10px; }
QFrame#Capsule { background-color: @field@; border: 1px solid @border@; border-radius: 9px; }
QFrame#Capsule QPushButton#Transport, QFrame#Capsule QPushButton#MuteButton, QFrame#Capsule QToolButton { border-radius: 7px; }
QFrame#Capsule QToolButton#Tool::menu-indicator { image: none; width: 0px; }
QFrame#Capsule QToolButton#Tool { min-height: 16px; min-width: 20px; padding: 1px 3px; }
QFrame#Capsule QToolButton#Transport { background: transparent; border: none; padding: 2px 5px; border-radius: 7px; }
QFrame#Capsule QToolButton#Transport:hover { background-color: @btn_hover@; }
QPushButton#SegButton { background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 4px 9px; color: @text@; }
QPushButton#SegButton:hover { background-color: @soft@; color: #ffffff; }
QPushButton#SegButton:pressed { background-color: @soft2@; }
QPushButton#SegButton:checked { background-color: @soft2@; border-color: @accent@; color: #ffffff; }
QPushButton#MuteButton { background: transparent; border: none; padding: 2px 6px; font-size: 12px; border-radius: 7px; }
QToolButton#Tool { background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 3px;
                   font-size: 15px; color: @muted@; min-width: 26px; min-height: 26px; }
QToolButton#Tool:hover { background-color: @btn_hover@; color: @text@; border-color: transparent; }
QToolButton#Tool:checked { background-color: @soft2@; color: #ffffff; border-color: @soft2@; }
QFrame#ToolsPanel QToolButton#Tool { min-width: 0px; min-height: 0px; padding: 0px; border-radius: 7px; }
QPushButton#ImportCard { text-align: left; background-color: @panel@; border: 1px solid @border@; border-radius: 14px; }
QPushButton#ImportCard:hover { border-color: @accent@; background-color: @panel2@; }
QPushButton#RecentRow { text-align: left; background-color: @panel@; border: 1px solid @border@; border-radius: 10px; }
QPushButton#RecentRow:hover { border-color: @soft2@; background-color: @panel2@; }
QLabel#CardTitle { color: @text@; font-size: 14px; font-weight: 600; }
QPushButton#ImportCard QLabel, QPushButton#RecentRow QLabel { background: transparent; }
QToolButton#SectionHead, QToolButton#SectionHead:checked { background: transparent; color: @text@; border: none;
                                                           font-weight: 600; font-size: 12px; }
QToolButton#SectionHead:hover { background-color: @btn_hover@; }
QLabel#ExportPoster { background-color: #000000; border: 1px solid @border@; border-radius: 10px; color: @muted@; }
QFrame#Separator { color: @border@; background-color: @border@; max-height: 1px; border: none; }

/* ---- ventanas de opciones: navegación a la izquierda con iconos y tarjetas por grupo ---- */
QFrame#PrefSide { background-color: @panel@; border: none; border-right: 1px solid @border@; }
QListWidget#PrefNav { background: transparent; border: none; padding: 4px 10px; outline: 0; }
QListWidget#PrefNav::item { padding: 9px 12px; margin: 2px 0; border-radius: 9px; color: @muted@; }
QListWidget#PrefNav::item:hover { background-color: @btn@; color: @text@; }
QListWidget#PrefNav::item:selected { background-color: @soft@; color: #ffffff; }
QLabel#PrefTitle { color: #ffffff; font-size: 19px; font-weight: 600; }
QLabel#PrefSubtitle { color: @muted@; font-size: 11px; }
QLabel#PrefGroup { color: @accent_hi@; font-weight: 600; padding-top: 6px; }
QFrame#Card { background-color: @panel@; border: 1px solid @border@; border-radius: 12px; }
QFrame#Card QLabel, QFrame#Card QCheckBox { background: transparent; }
QLabel#CardHead { color: #ffffff; font-size: 12px; font-weight: 600; }
QLabel#SideBrand { color: #ffffff; font-size: 14px; font-weight: 600; padding: 4px 2px; background: transparent; }
QLabel#Pill { background-color: @soft@; color: @accent_hi@; border-radius: 9px; padding: 2px 9px; font-weight: 600; }
QLabel#Ok { color: #6ee7a8; }
QLabel#Warn { color: @danger@; }
QFrame#ExportSection { background-color: @panel@; border: 1px solid @border@; border-radius: 12px; }
QFrame#ExportSection QWidget { background: transparent; }
QFrame#ExportSection QComboBox, QFrame#ExportSection QLineEdit, QFrame#ExportSection QSpinBox, QFrame#ExportSection QDoubleSpinBox { background-color: @field@; }
QFrame#ExportSection QPushButton { background-color: @btn@; }
QFrame#ExportSection QPushButton:hover { background-color: @btn_hover@; }
QFrame#QueueEmpty { background-color: @panel@; border: 1px dashed @border2@; border-radius: 12px; }

/* ---- campos ---- */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QKeySequenceEdit {
    background-color: @field@; color: @text@; border: 1px solid @border2@;
    border-radius: 7px; padding: 4px 7px; selection-background-color: @accent@; selection-color: #ffffff;
}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover { border-color: #443f53; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: @accent@; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled { color: #5d586a; border-color: @border@; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow { image: url(@ui@/down.svg); width: 10px; height: 10px; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url(@ui@/up.svg); width: 8px; height: 8px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url(@ui@/down.svg); width: 8px; height: 8px; }
QComboBox QAbstractItemView { background-color: @panel2@; color: @text@; border: 1px solid @border2@; border-radius: 8px;
                              padding: 4px; outline: 0; selection-background-color: @soft2@; selection-color: #ffffff; }
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { border: none; width: 16px; }

/* ---- listas, tablas y pestañas ---- */
QListWidget, QTreeWidget, QTreeView, QListView, QTableWidget, QTableView {
    background-color: @field@; color: #dcd9e3; border: 1px solid @border@; border-radius: 9px; padding: 3px; outline: 0;
    alternate-background-color: @panel@; gridline-color: @border@;
}
QListWidget::item, QListView::item { padding: 4px; border-radius: 6px; }
QListWidget::item:hover, QTreeWidget::item:hover, QTreeView::item:hover, QListView::item:hover { background-color: @btn@; }
QListWidget::item:selected, QTreeWidget::item:selected, QTreeView::item:selected, QListView::item:selected,
QTableWidget::item:selected, QTableView::item:selected { background-color: @soft2@; color: #ffffff; }
QTreeWidget::item, QTreeView::item { padding: 5px 2px; border-radius: 6px; }
QPushButton#PanelAction { background-color: @btn@; border: 1px solid @border@; border-radius: 9px; padding: 6px 8px; color: @text@; }
QPushButton#PanelAction:hover { background-color: @btn_hover@; border-color: @soft2@; color: #ffffff; }
QPushButton#PanelAction:pressed { background-color: @soft@; }
QPushButton#PanelPrimary:disabled, QPushButton#PanelAction:disabled { background-color: @panel2@; border-color: @border@; color: @muted@; }
QLabel#ToolState { color: @muted@; font-size: 11px; padding: 1px 8px; border: 1px solid @border@; border-radius: 9px; }
QLabel#ToolState[on="true"] { color: #ffffff; border-color: @accent@; background-color: @soft@; }
QLabel#ClipperTitle { color: #ffffff; font-size: 18px; font-weight: 700; }
QLabel#FileChip { color: @text@; background-color: @field@; border: 1px solid @border@; border-radius: 10px; padding: 5px 12px; }
QLabel#StepBadge { color: #ffffff; background-color: @soft2@; border: 1px solid @accent@; border-radius: 14px; font-weight: 700; }
QFrame#MomentRow { background-color: @panel2@; border: 1px solid @border@; border-radius: 10px; }
QFrame#MomentRow:hover { border-color: @soft2@; }
QFrame#MomentRow[current="true"] { border-color: @accent@; background-color: @soft@; }
QLabel#MomentThumb { background-color: @field@; border: 1px solid @border@; border-radius: 6px; color: @muted@; font-size: 16px; font-weight: 700; }
QLabel#MomentTitle { color: #ffffff; font-weight: 600; }
QLabel#Chip { color: @text@; background-color: @field@; border: 1px solid @border@; border-radius: 8px; padding: 1px 7px; font-size: 11px; }
QProgressBar#ScoreBar { background-color: @field@; border: none; border-radius: 3px; }
QProgressBar#ScoreBar::chunk { background-color: @accent@; border-radius: 3px; }
QLabel#Hint[error="true"] { color: #f87171; }
QPushButton#PanelPrimary { background-color: @soft@; border: 1px solid @soft2@; border-radius: 9px; padding: 7px 12px;
                           color: #ffffff; font-weight: 600; }
QPushButton#PanelPrimary:hover { background-color: @soft2@; border-color: @accent@; }
QHeaderView { background: transparent; border: none; }
QHeaderView::section { background-color: @panel2@; color: @muted@; border: none; border-bottom: 1px solid @border@;
                       padding: 5px 8px; font-weight: 600; }
QTableCornerButton::section { background-color: @panel2@; border: none; }
QTabWidget::pane { border: 1px solid @border@; background: @panel@; top: -1px; border-radius: 9px; }
QTabBar::tab { background: transparent; color: @muted@; padding: 6px 14px; border: none; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #ffffff; border-bottom: 2px solid @accent@; }
QTabBar::tab:hover { color: @text@; }

QSlider::groove:horizontal { height: 4px; background: @border2@; border-radius: 2px; }
QSlider::sub-page:horizontal { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 @accent@, stop:1 @accent2@); border-radius: 2px; }
QSlider::handle:horizontal { background: #ffffff; border: 2px solid @accent@; width: 10px; height: 10px; margin: -5px 0; border-radius: 7px; }
QSlider::handle:horizontal:hover { border-color: @accent2@; }
QSlider::groove:vertical { width: 4px; background: @border2@; border-radius: 2px; }
QSlider::add-page:vertical { background: qlineargradient(x1:0, y1:1, x2:0, y2:0, stop:0 @accent@, stop:1 @accent2@); border-radius: 2px; }
QSlider::handle:vertical { background: #ffffff; border: 2px solid @accent@; width: 10px; height: 10px; margin: 0 -5px; border-radius: 7px; }

QScrollBar:horizontal { background: transparent; height: 10px; margin: 1px; }
QScrollBar::handle:horizontal { background: #3a3546; min-width: 30px; border-radius: 4px; }
QScrollBar::handle:horizontal:hover { background: @accent@; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 1px; }
QScrollBar::handle:vertical { background: #3a3546; min-height: 30px; border-radius: 4px; }
QScrollBar::handle:vertical:hover { background: @accent@; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QSplitter::handle { background-color: @bg@; }
QSplitter::handle:horizontal { width: 6px; }
QSplitter::handle:vertical { height: 6px; }
QSplitter::handle:hover { background-color: @soft2@; }
QSplitter::handle:pressed { background-color: @accent@; }

QStatusBar { background-color: @bg@; color: @muted@; border-top: 1px solid @border@; }
QStatusBar::item { border: none; }
QProgressBar { background-color: @field@; border: 1px solid @border@; border-radius: 6px; text-align: center; color: #ffffff; min-height: 10px; }
QProgressBar::chunk { border-radius: 5px; background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 @accent@, stop:1 @accent2@); }
QCheckBox, QRadioButton { spacing: 8px; background: transparent; }
QCheckBox::indicator, QRadioButton::indicator { width: 15px; height: 15px; border: 1px solid @border2@; background-color: @field@; }
QCheckBox::indicator { border-radius: 5px; }
QRadioButton::indicator { border-radius: 8px; }
QCheckBox::indicator:hover, QRadioButton::indicator:hover { border-color: @accent@; }
QCheckBox::indicator:checked { background-color: @accent@; border-color: @accent_hi@; image: url(@check@); }
QRadioButton::indicator:checked { background-color: @field@; border: 5px solid @accent@; width: 7px; height: 7px; }
QCheckBox::indicator:disabled { background-color: @panel@; border-color: @border@; }
QGroupBox { border: 1px solid @border@; border-radius: 10px; margin-top: 14px; padding: 10px 8px 8px 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; color: @accent_hi@; font-weight: 600; }
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QMessageBox QLabel { color: @text@; }
"""

_CHECK_SVG = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'><path d='M3.5 8.4l2.9 2.9 6.1-6.6' "
              "fill='none' stroke='#ffffff' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'/></svg>")


def _chevron(points: str) -> str:
    return ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'><path d='" + points + "' fill='none' "
            "stroke='#a59fb6' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'/></svg>")


def check_svg() -> str:
    """La marca de las casillas activadas (la escribe la ventana en su caché y la pasa a build_stylesheet)."""
    return _CHECK_SVG


def ui_svgs() -> Dict[str, str]:
    """Imágenes de la hoja de estilo, por nombre de archivo: van todas en la misma carpeta que check.svg."""
    return {"check.svg": _CHECK_SVG, "down.svg": _chevron("M4 6l4 4 4-4"), "up.svg": _chevron("M4 10l4-4 4 4")}


def build_stylesheet(theme: str, check_path: str = "") -> str:
    pal = _PALETTES.get(theme, _PALETTES[THEMES[0]])
    css = _TEMPLATE
    if check_path:
        css = css.replace("@check@", check_path.replace("\\", "/"))
        css = css.replace("@ui@", os.path.dirname(check_path).replace("\\", "/"))
    else:
        css = css.replace(" image: url(@check@);", "")
        css = "\n".join(line for line in css.split("\n") if "@ui@" not in line)
    for key, value in pal.items():
        css = css.replace(f"@{key}@", value)
    return css


# Colores del dibujo de la línea de tiempo. Video en morado, audio en rojos rosados (cada origen con su matiz),
# imágenes en magenta y textos en rosa claro; el cabezal en rojo para que destaque sobre los clips morados.
_CLIPS = dict(video="#6c4bdc", audio="#b8233c", audio_linked="#8f1c30", audio_wav="#c92a43",
              audio_mp3="#c2402b", audio_other="#9a2552",
              image="#8a3cc4", textclip="#a0275a", clip_text="#ffffff",
              nest="#4a5bd0", nest_audio="#9a2f5c", adjust="#5a5470",
              playhead="#e8233f", snap="#f4eef2", accent="#9b6bff", wave="#f4eef2", on_accent="#ffffff")

_TIMELINE: Dict[str, Dict[str, str]] = {
    THEMES[0]: dict(bg="#0b0a10", ruler="#121119", header="#14121b", lane_a="#0f0e15", lane_b="#0c0b11",
                    grid="#221f2b", text="#e7e4ef", muted="#857f95", **_CLIPS),
    THEMES[1]: dict(bg="#1a191d", ruler="#222126", header="#26252b", lane_a="#1f1e23", lane_b="#1b1a1f",
                    grid="#333139", text="#e2e0e6", muted="#938f9b", **_CLIPS),
    THEMES[2]: dict(bg="#000000", ruler="#09080c", header="#0d0c11", lane_a="#050407", lane_b="#020203",
                    grid="#1b1922", text="#e2e0e6", muted="#7f7b89", **_CLIPS),
}

_active = THEMES[0]


def set_active(theme: str) -> None:
    """Tema en uso: los dibujos propios (lienzos, superposiciones) toman de aquí su acento al crearse."""
    global _active
    _active = theme if theme in _PALETTES else THEMES[0]


def current() -> Dict[str, str]:
    """Todos los colores del tema en uso."""
    return dict(_PALETTES[_active])


def timeline_palette(theme: str) -> Dict[str, str]:
    """Todos los colores que usa el dibujo de la línea de tiempo, como texto '#rrggbb'."""
    return dict(_TIMELINE.get(theme, _TIMELINE[THEMES[0]]))


def palette(theme: str) -> Dict[str, str]:
    """Todos los colores de la interfaz del tema (para los controles que se dibujan a mano)."""
    return dict(_PALETTES.get(theme, _PALETTES[THEMES[0]]))


def accent_colors(theme: str) -> Dict[str, str]:
    """Acento del tema: {'accent', 'accent_hi', 'on_accent'} (para íconos y dibujos propios)."""
    pal = _PALETTES.get(theme, _PALETTES[THEMES[0]])
    return {k: pal[k] for k in ("accent", "accent_hi", "on_accent")}
